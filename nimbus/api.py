"""Пользовательский API агента поддержки."""

import asyncio
import json
import logging
from uuid import UUID

import anyio
import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from . import agent, retrieval, store
from .common import CONFIG, VERSION, db, identity, one
from .schemas import Confirmation, CreateTicket, Fact, Message, Ticket

app = FastAPI(title="Агент поддержки")


async def connection():
    async with await db() as conn:
        yield conn


def owner(user=Depends(identity)):
    return user["user_id"]


@app.get("/health")
async def health(conn=Depends(connection)):
    return {"version": VERSION, **await one(conn, "SELECT count(*) AS chunks FROM chunks")}


@app.put("/memory/{key}")
async def put_fact(key: str, body: Fact, user=Depends(owner), conn=Depends(connection)):
    try:
        return await retrieval.remember(conn, user, key, body.value)
    except httpx.HTTPError as error:
        raise HTTPException(503, "Эмбеддинги недоступны") from error


@app.get("/memory/{key}")
async def get_fact(key: str, user=Depends(owner), conn=Depends(connection)):
    row = await one(
        conn,
        """
        SELECT key,value,version FROM facts WHERE owner_id=%s AND key=%s AND NOT deleted
    """,
        (user, key),
    )
    if not row:
        raise HTTPException(404, "Факт не найден")
    return row


@app.delete("/memory/{key}")
async def delete_fact(key: str, user=Depends(owner), conn=Depends(connection)):
    await conn.execute(
        """
        UPDATE facts SET value='',deleted=true,version=version+1 WHERE owner_id=%s AND key=%s
    """,
        (user, key),
    )
    return {"deleted": key}


@app.get("/requests/{request_id}")
async def status(request_id: UUID, user=Depends(owner), conn=Depends(connection)):
    row = await one(
        conn,
        """
        SELECT request_id,state,dialog,created_at FROM requests WHERE request_id=%s AND owner_id=%s
    """,
        (request_id, user),
    )
    if not row:
        raise HTTPException(404, "Запрос не найден")
    return row


@app.get("/dialogs/{dialog}")
async def history(dialog: str, user=Depends(owner), conn=Depends(connection)):
    rows = await conn.execute(
        """
        SELECT question,answer FROM messages JOIN requests USING(request_id)
        WHERE owner_id=%s AND dialog=%s ORDER BY messages.created_at
    """,
        (user, dialog),
    )
    return await rows.fetchall()


def event(name, **data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post("/dialogs/{dialog}/chat")
async def chat(dialog: str, body: Message, user=Depends(owner), conn=Depends(connection)):
    request_id = await store.begin(conn, user, dialog)

    async def stream():
        trace, draft, parts = [], {}, []
        state = "cancelled"
        try:
            yield event("start", request_id=request_id)
            async with asyncio.timeout(CONFIG["runtime"]["timeout"]):
                async for text in agent.run(conn, user, dialog, body.text, trace, draft):
                    parts.append(text)
                    yield event("text", text=text)
                answer = "".join(parts)
                if not answer.strip():
                    raise agent.AgentError("empty_answer")
                proposal_id = await store.save_answer(
                    conn, user, dialog, request_id, body.text, answer, trace, draft
                )
                state = "completed"
                if proposal_id:
                    yield event("proposal", proposal_id=proposal_id, draft=draft)
        except (TimeoutError, httpx.TimeoutException):
            state = "timeout"
        except agent.AgentError as error:
            state = str(error)
        except (ValidationError, ValueError):
            state = "invalid_command"
        except (httpx.HTTPError, RuntimeError) as error:
            state = "dependency_error"
            trace.append({"error": type(error).__name__})
        except Exception:
            state = "internal_error"
            logging.getLogger(__name__).exception("Request %s failed", request_id)
        finally:
            # При отключении клиента Starlette отменяет задачу, включая чтение HTTP-потока LLM.
            if state != "completed":
                with anyio.CancelScope(shield=True):
                    await store.finish(conn, request_id, state, trace)
        yield event("finish", state=state)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/dialogs/{dialog}/confirm")
async def confirm(dialog: str, body: Confirmation, user=Depends(owner), conn=Depends(connection)):
    request_id = await store.begin(conn, user, dialog)
    trace = [{"proposal_id": str(body.proposal_id)}]
    try:
        draft = await store.confirm(conn, user, dialog, body)
    except (HTTPException, psycopg.errors.UniqueViolation) as error:
        await store.finish(conn, request_id, "rejected", trace)
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(409, "Ключ уже использован для другого предложения") from error

    operation = CreateTicket(operation_id=body.proposal_id, draft=draft)
    trace.append({"tool": "create_ticket", "arguments": operation.model_dump(mode="json")})
    try:
        result = await agent.domain(user, "/tickets", Ticket, operation)
        ticket_id = result["ticket_id"]
    except (httpx.HTTPError, ValidationError, KeyError) as error:
        trace.append({"error": type(error).__name__})
        await store.finish(conn, request_id, "uncertain", trace)
        raise HTTPException(
            503,
            {
                "request_id": request_id,
                "state": "uncertain",
                "message": "Повторите подтверждение с тем же ключом",
            },
        ) from error

    trace.append({"result": result})
    async with conn.transaction():
        await conn.execute(
            "UPDATE proposals SET ticket_id=%s WHERE proposal_id=%s", (ticket_id, body.proposal_id)
        )
        await store.finish(conn, request_id, "completed", trace)
    return {"request_id": request_id, "ticket_id": ticket_id}
