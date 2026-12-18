"""Сгенерировать токены только для этого стенда. Существующий .env не меняем."""

import json
from pathlib import Path
from secrets import token_hex

state = json.loads(Path("data/service_state.json").read_text())
keys = ["POSTGRES_PASSWORD", "DOMAIN_SECRET"]
keys += ["TOKEN_" + user["user_id"].upper() for user in state["identities"]]
if not Path(".env").exists():
    with Path(".env").open("x") as env:
        for key in keys:
            print(f"{key}={token_hex(24)}", file=env)
    Path(".env").chmod(0o600)
