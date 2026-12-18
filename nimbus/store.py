"""Журнал запросов, завершённые диалоги и подтверждения."""

import json
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from .common import SECRET, TOKENS, VERSION, one


async def begin(conn, owner, dialog):
    # Блокировка живёт до закрытия соединения и охватывает весь поток ответа.
    lock = await one(
        conn, "SELECT pg_try_advisory_lock(hashtextextended(%s,0)) AS ok", (f"{owner}:{dialog}",)
    )
    if not lock["ok"]:
        raise HTTPException(409, "В этом диалоге уже есть активный запрос")
    request_id = str(uuid4())
    await conn.execute("INSERT INTO dialogs VALUES (%s,%s) ON CONFLICT DO NOTHING", (owner, dialog))
    await conn.execute(
        """
        INSERT INTO requests (request_id,owner_id,dialog,state,config)
        VALUES (%s,%s,%s,'running',%s)
    """,
        (request_id, owner, dialog, Jsonb(VERSION)),
    )
    return request_id


async def finish(conn, request_id, state, trace):
    raw = json.dumps(trace, ensure_ascii=False)
    for secret in [SECRET, *TOKENS.values()]:
        raw = raw.replace(secret, "[redacted]")
    await conn.execute(
        "UPDATE requests SET state=%s,trace=%s::jsonb WHERE request_id=%s", (state, raw, request_id)
    )


async def save_answer(conn, owner, dialog, request_id, question, answer, trace, draft):
    proposal_id = None
    async with conn.transaction():
        if draft:
            proposal_id = str(uuid4())
            await conn.execute(
                """
                UPDATE proposals SET state='obsolete'
                WHERE owner_id=%s AND dialog=%s AND state='pending'
            """,
                (owner, dialog),
            )
            await conn.execute(
                """
                INSERT INTO proposals (proposal_id,owner_id,dialog,draft,state)
                VALUES (%s,%s,%s,%s,'pending')
            """,
                (proposal_id, owner, dialog, Jsonb(draft)),
            )
            trace.append({"proposal_id": proposal_id, "draft": draft})
        await conn.execute(
            "INSERT INTO messages (request_id,question,answer) VALUES (%s,%s,%s)",
            (request_id, question, answer),
        )
        await finish(conn, request_id, "completed", trace)
    return proposal_id


async def confirm(conn, owner, dialog, body):
    # Фиксируем решение до HTTP. Неизменяемый proposal_id служит ключом во внешнем API.
    async with conn.transaction():
        proposal = await one(
            conn,
            """
            SELECT * FROM proposals WHERE proposal_id=%s AND owner_id=%s AND dialog=%s FOR UPDATE
        """,
            (body.proposal_id, owner, dialog),
        )
        if not proposal:
            raise HTTPException(404, "Предложение не найдено")
        if proposal["state"] == "obsolete":
            raise HTTPException(409, "Текст изменился. Подтвердите новый проект")
        if proposal["confirmation_key"] not in (None, body.idempotency_key):
            raise HTTPException(409, "Используйте прежний ключ подтверждения")
        await conn.execute(
            """
            UPDATE proposals SET state='confirmed',confirmation_key=%s WHERE proposal_id=%s
        """,
            (body.idempotency_key, body.proposal_id),
        )
        return proposal["draft"]
