"""Изолированное окружение для тестов и эксперимента."""

import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager

import httpx

from nimbus.common import LAB, one
from nimbus.seed import seed_domain


async def reset(conn):
    if not LAB or conn.info.dbname != "nimbus_lab":
        raise RuntimeError("Сброс разрешён только в nimbus_lab")
    async with conn.transaction():
        await conn.execute("""
            TRUNCATE messages,requests,dialogs,proposals,memory_index,facts,
            domain.accounts,domain.statuses,domain.tickets,domain.faults
        """)
        await seed_domain(conn)


async def lose_response(conn):
    await conn.execute("INSERT INTO domain.faults VALUES ('lost_write_response_once')")


async def created(conn):
    rows = await conn.execute("""
        SELECT ticket_id,owner_id,tenant_id,operation_id FROM domain.tickets
        WHERE operation_id IS NOT NULL ORDER BY ticket_id
    """)
    return await rows.fetchall()


async def request_log(conn, request_id):
    return await one(conn, "SELECT * FROM requests WHERE request_id=%s", (request_id,))


@asynccontextmanager
async def server(app="nimbus.api:app"):
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", app, "--log-level", "warning"])
    try:
        async with httpx.AsyncClient() as http:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Агент не запустился")
                try:
                    r = await http.get("http://127.0.0.1:8000/health")
                    r.raise_for_status()
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.1)
            else:
                raise TimeoutError("Агент не запустился за 10 секунд")
        yield process.pid
    finally:
        process.terminate()
        process.wait(timeout=15)
