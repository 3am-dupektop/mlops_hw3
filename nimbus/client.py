"""Командный клиент и общая функция для измерения задержек на стороне клиента."""

import argparse
import asyncio
import json
import os
from time import perf_counter

import httpx
from dotenv import load_dotenv

load_dotenv()


def client(user="alice"):
    return httpx.AsyncClient(
        base_url="http://127.0.0.1:8000",
        timeout=120,
        headers={"Authorization": "Bearer " + os.environ["TOKEN_" + user.upper()]},
    )


async def chat(http, dialog, question, show=False):
    result = {"text": "", "state": "disconnected", "first_s": None}
    start = perf_counter()
    async with http.stream("POST", f"/dialogs/{dialog}/chat", json={"text": question}) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                kind = line[7:]
            if not line.startswith("data: "):
                continue
            data = json.loads(line[6:])
            if kind == "text":
                if result["first_s"] is None and data["text"].strip():
                    result["first_s"] = round(perf_counter() - start, 4)
                result["text"] += data["text"]
                if show:
                    print(data["text"], end="", flush=True)
            else:
                result.update(data)
                if show:
                    print("\n" + kind, json.dumps(data, ensure_ascii=False))
    result["total_s"] = round(perf_counter() - start, 4)
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default="alice")
    parser.add_argument(
        "command", choices=["chat", "confirm", "remember", "forget", "recall", "history", "health"]
    )
    parser.add_argument("args", nargs="*")
    args = parser.parse_args()
    async with client(args.user) as http:
        match [args.command, *args.args]:
            case ["chat", dialog, question]:
                await chat(http, dialog, question, show=True)
                return
            case ["history", dialog]:
                response = await http.get(f"/dialogs/{dialog}")
            case ["remember", key, value]:
                response = await http.put(f"/memory/{key}", json={"value": value})
            case ["recall", key]:
                response = await http.get(f"/memory/{key}")
            case ["forget", key]:
                response = await http.delete(f"/memory/{key}")
            case ["confirm", dialog, proposal, key]:
                response = await http.post(
                    f"/dialogs/{dialog}/confirm",
                    json={"proposal_id": proposal, "idempotency_key": key},
                )
            case ["health"]:
                for url in (
                    os.getenv("DOMAIN_URL"),
                    os.getenv("LLM_URL", "http://127.0.0.1:8080/v1").removesuffix("/v1"),
                    os.getenv("EMBED_URL", "http://127.0.0.1:8081/v1").removesuffix("/v1"),
                ):
                    if not url:
                        continue
                    async with httpx.AsyncClient() as probe:
                        info = await probe.get(url + "/health", timeout=5)
                    info.raise_for_status()
                    print(url, info.json())
                response = await http.get("/health")
            case _:
                parser.error("Проверьте аргументы команды в README.md")
        print(response.json())
        response.raise_for_status()


if __name__ == "__main__":
    asyncio.run(main())
