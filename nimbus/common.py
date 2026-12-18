import json
import os
import tomllib
from hashlib import sha256
from pathlib import Path
from secrets import compare_digest

import psycopg
from fastapi import Header, HTTPException
from psycopg.rows import dict_row

DATA = Path("data")
STATE = json.loads((DATA / "service_state.json").read_text())
TOKENS = {u["user_id"]: os.environ["TOKEN_" + u["user_id"].upper()] for u in STATE["identities"]}
SECRET = os.environ["DOMAIN_SECRET"]
CONFIG = tomllib.loads(Path("config.toml").read_text())
PRESET = os.getenv("CONFIG", "baseline")
WEIGHT = CONFIG["retrieval"][PRESET]
LAB = os.environ["POSTGRES_DB"] == "nimbus_lab"


def digest(paths):
    h = sha256()
    for path in sorted(paths):
        h.update(str(path).encode())
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


VERSION = {
    "code": digest(
        [
            *Path("nimbus").glob("*.py"),
            Path("nimbus/schema.sql"),
            Path("uv.lock"),
            Path("tools/local_models.sh"),
        ]
    ),
    "config": digest([Path("config.toml")]),
    "data": digest(DATA.glob("*.json*")),
    "preset": PRESET,
    "word_weight": WEIGHT,
    "model": CONFIG["model"]["name"],
}


async def db():
    return await psycopg.AsyncConnection.connect(
        dbname=os.environ["POSTGRES_DB"],
        user="postgres",
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=4,
        autocommit=True,
        row_factory=dict_row,
    )


async def one(conn, sql, args=()):
    return await (await conn.execute(sql, args)).fetchone()


def identity(authorization: str = Header(default="")):
    for user in STATE["identities"]:
        if compare_digest(authorization, "Bearer " + TOKENS[user["user_id"]]):
            return user
    raise HTTPException(401, "Неверный токен")
