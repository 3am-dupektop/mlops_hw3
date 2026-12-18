"""Учебный HTTP-сервис. Ничего не знает про модели, диалоги или поиск."""

from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from psycopg.types.json import Jsonb

from .common import LAB, SECRET, db, identity, one
from .schemas import Account, CreateTicket, Service, Status, Ticket


@asynccontextmanager
async def lifespan(app):
    async with await db() as conn:
        await conn.execute(Path("nimbus/schema.sql").read_text())
        if LAB:
            await conn.execute("CREATE TABLE IF NOT EXISTS domain.faults (name text PRIMARY KEY)")
    yield


app = FastAPI(title="NimbusDesk", lifespan=lifespan)


def caller(user=Depends(identity), x_service_key: str = Header(default="")):
    if not compare_digest(x_service_key, SECRET):
        raise HTTPException(403, "Требуется сервисный ключ")
    return user


@app.get("/health")
async def health():
    async with await db() as conn:
        return await one(
            conn, "SELECT extversion AS pgvector FROM pg_extension WHERE extname='vector'"
        )


@app.get("/account", response_model=Account)
async def account(user=Depends(caller)):
    async with await db() as conn:
        row = await one(
            conn, "SELECT data FROM domain.accounts WHERE tenant_id=%s", (user["tenant_id"],)
        )
        if not row:
            raise HTTPException(404, "Аккаунт не найден")
        return row["data"]


@app.get("/status/{service_id}", response_model=Status)
async def status(service_id: Service, user=Depends(caller)):
    async with await db() as conn:
        row = await one(
            conn,
            """
            SELECT s.data FROM domain.statuses s JOIN domain.accounts a
            ON s.region=a.data->>'region' WHERE a.tenant_id=%s AND s.service_id=%s
        """,
            (user["tenant_id"], service_id),
        )
        if not row:
            raise HTTPException(404, "Статус не найден")
        return row["data"]


@app.get("/tickets/{ticket_id}", response_model=Ticket)
async def ticket(ticket_id: str, user=Depends(caller)):
    async with await db() as conn:
        row = await one(
            conn,
            """
            SELECT data FROM domain.tickets WHERE ticket_id=%s AND owner_id=%s AND tenant_id=%s
        """,
            (ticket_id, user["user_id"], user["tenant_id"]),
        )
        if not row:
            raise HTTPException(404, "Обращение недоступно")
        return row["data"]


@app.post("/tickets", response_model=Ticket)
async def create_ticket(body: CreateTicket, user=Depends(caller)):
    owner, tenant = user["user_id"], user["tenant_id"]
    ticket_id = "T" + uuid4().hex[:12].upper()
    data = Ticket(
        **body.draft.model_dump(),
        ticket_id=ticket_id,
        user_id=owner,
        tenant_id=tenant,
        status="open",
    ).model_dump()
    lose_response = False
    async with await db() as conn, conn.transaction():
        inserted = await one(
            conn,
            """
            INSERT INTO domain.tickets (ticket_id, owner_id, tenant_id, data, operation_id)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (operation_id) DO NOTHING RETURNING ticket_id
        """,
            (ticket_id, owner, tenant, Jsonb(data), body.operation_id),
        )
        if not inserted:
            saved = await one(
                conn, "SELECT data FROM domain.tickets WHERE operation_id=%s", (body.operation_id,)
            )
            if any(
                saved["data"][k] != v for k, v in data.items() if k not in ("ticket_id", "status")
            ):
                raise HTTPException(409, "Конфликт операции")
            return saved["data"]
        if LAB:
            lose_response = await one(
                conn,
                """
                DELETE FROM domain.faults WHERE name='lost_write_response_once' RETURNING name
            """,
            )
    if lose_response:
        # Только в лабораторной БД. После COMMIT обрываем HTTP до передачи тела.
        return Response(content=b"", headers={"Content-Length": "1", "Connection": "close"})
    return data
