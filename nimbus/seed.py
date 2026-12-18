"""Повторяемая загрузка учебных данных и переиндексация корпуса."""

import asyncio
import json
from textwrap import wrap

from psycopg.types.json import Jsonb

from . import models
from .common import CONFIG, DATA, STATE, db


async def seed_domain(conn):
    async with conn.transaction():
        for item in STATE["accounts"]:
            await conn.execute(
                """
                INSERT INTO domain.accounts VALUES (%s,%s)
                ON CONFLICT (tenant_id) DO UPDATE SET data=excluded.data
            """,
                (item["tenant_id"], Jsonb(item)),
            )
        for item in STATE["service_statuses"]:
            await conn.execute(
                """
                INSERT INTO domain.statuses VALUES (%s,%s,%s)
                ON CONFLICT (region,service_id) DO UPDATE SET data=excluded.data
            """,
                (item["region"], item["service_id"], Jsonb(item)),
            )
        for item in STATE["tickets"]:
            await conn.execute(
                """
                INSERT INTO domain.tickets (ticket_id,owner_id,tenant_id,data)
                VALUES (%s,%s,%s,%s) ON CONFLICT (ticket_id) DO NOTHING
            """,
                (item["ticket_id"], item["user_id"], item["tenant_id"], Jsonb(item)),
            )


async def index(conn, documents):
    current = {}
    for doc in documents:
        if doc["scope"] != "public" or doc["status"] != "current":
            continue
        key = doc["document_id"]
        if key not in current or doc["version"] > current[key]["version"]:
            current[key] = doc

    chunks = []
    for doc in current.values():
        for number, body in enumerate(wrap(doc["text"], CONFIG["retrieval"]["chunk_size"])):
            vector = await models.embed(doc["title"] + "\n" + body)
            chunks.append(
                (
                    doc["document_id"],
                    doc["version"],
                    number,
                    doc["title"],
                    body,
                    doc["source_kind"],
                    str(vector),
                )
            )

    # Корпус маленький. Заменяем его целиком после успешного вычисления всех векторов.
    async with conn.transaction():
        await conn.execute("LOCK TABLE chunks IN SHARE ROW EXCLUSIVE MODE")
        await conn.execute("DELETE FROM chunks")
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO chunks VALUES (%s,%s,%s,%s,%s,%s,%s::vector)", chunks
            )
    return len(chunks)


async def seed():
    docs = [json.loads(line) for line in (DATA / "knowledge.jsonl").read_text().splitlines()]
    async with await db() as conn:
        await seed_domain(conn)
        print("Индексировано фрагментов:", await index(conn, docs))


if __name__ == "__main__":
    asyncio.run(seed())
