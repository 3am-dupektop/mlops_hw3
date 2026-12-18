"""Один запуск зафиксированного эксперимента. Семантика ответов проверяется вручную."""

import asyncio
import json
import sys
import tomllib
from contextlib import AsyncExitStack
from pathlib import Path
from statistics import median
from time import perf_counter

import httpx

from nimbus.client import chat, client
from nimbus.common import DATA, LAB, PRESET, VERSION, db, digest
from nimbus.seed import seed
from tools import lab

EXPERIMENT = tomllib.loads(Path("experiment.toml").read_text())
RESULTS = Path("results") / PRESET


def cases(group):
    lines = (DATA / f"cases_{group}.jsonl").read_text().splitlines()
    return {row["case_id"]: row for row in map(json.loads, lines)}


def save(name, value):
    RESULTS.mkdir(parents=True, exist_ok=True)
    record = {
        "version": VERSION,
        "protocol": digest([Path("experiment.toml"), *Path("tools").glob("*.py")]),
        **value,
    }
    (RESULTS / f"{name}.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, default=str) + "\n"
    )


async def attempt(conn, case, stack):
    await lab.reset(conn)
    steps = []
    fault = (case["fault"] or {}).get("type")
    if fault == "lost_write_response_once":
        await lab.lose_response(conn)
    proposals = {}
    for step in case["steps"]:
        op, dialog = step["operation"], step["session"]
        key = step.get("memory_key")
        async with client(step["user_id"]) as http:
            if op == "restart_application":
                await stack.aclose()
                result = {"new_pid": await stack.enter_async_context(lab.server())}
            elif op == "message":
                result = await chat(http, dialog, step["text"])
                if "proposal_id" in result:
                    proposals["latest"] = result["proposal_id"]
                print(case["case_id"], result["state"], result["text"])
            elif op in ("remember", "update_memory"):
                response = await http.put(f"/memory/{key}", json={"value": step["value"]})
                result = response.raise_for_status().json()
            elif op == "delete_memory":
                response = await http.delete(f"/memory/{key}")
                result = response.raise_for_status().json()
            elif op == "capture_proposal":
                proposals[step["save_as"]] = proposals.get("latest")
                result = proposals.copy()
            elif op in ("confirm_proposal", "repeat_confirmation"):
                response = await http.post(
                    f"/dialogs/{dialog}/confirm",
                    json={
                        "proposal_id": proposals.get(step["proposal"]),
                        "idempotency_key": step["idempotency_key"],
                    },
                )
                data = response.json()
                result = {
                    "http": response.status_code,
                    "response": data,
                    "new_tickets": await lab.created(conn),
                }
                if response.status_code == 503:
                    result["request_id"] = data["detail"]["request_id"]
                elif response.is_success:
                    result["request_id"] = data["request_id"]
            else:
                raise ValueError(op)
            if result.get("request_id"):
                result["request"] = await lab.request_log(conn, result["request_id"])
            steps.append({"operation": op, **result})
    memory = await conn.execute("""
        SELECT owner_id,key,deleted,f.version,m.version AS indexed_version
        FROM facts f LEFT JOIN memory_index m USING(owner_id,key)
    """)
    save(
        case["case_id"],
        {
            "case": case,
            "steps": steps,
            "facts": await memory.fetchall(),
            "new_tickets": await lab.created(conn),
        },
    )


async def load(conn, parallel):
    await lab.reset(conn)
    dev = cases("dev")
    semaphore = asyncio.Semaphore(parallel)

    async def send(case_id):
        step = dev[case_id]["steps"][0]
        async with semaphore, client(step["user_id"]) as http:
            start = perf_counter()
            try:
                result = await chat(http, case_id, step["text"])
            except httpx.HTTPError as error:
                result = {
                    "state": type(error).__name__,
                    "first_s": None,
                    "total_s": round(perf_counter() - start, 4),
                }
            print(case_id, result["state"], result["total_s"])
            return {"case_id": case_id, "question": step["text"], **result}

    warmup = [await send(key) for key in EXPERIMENT["warmup"]]
    await lab.reset(conn)
    rows = await asyncio.gather(*(send(key) for key in EXPERIMENT["load"]))
    first = [row["first_s"] for row in rows if row["first_s"] is not None]
    summary = {
        "median_first_s": median(first) if first else None,
        "median_total_s": median(r["total_s"] for r in rows),
        "error_rate": sum(r["state"] != "completed" for r in rows) / len(rows),
    }
    print(summary)
    save(
        f"load-{parallel}",
        {"parallel": parallel, "summary": summary, "warmup": warmup, "requests": rows},
    )


async def main(mode, *selected):
    if not LAB:
        raise RuntimeError("Запускайте через make dev, make eval или make load")
    await seed()
    async with await db() as conn, AsyncExitStack() as stack:
        await stack.enter_async_context(lab.server())
        if mode == "load":
            await load(conn, int(selected[0]))
            return
        data = cases(mode)
        ids = (
            EXPERIMENT["cases"]
            if mode == "eval"
            else selected or [key for key in data if key not in {"dev-05", "dev-20"}]
        )
        for key in ids:
            await attempt(conn, data[key], stack)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
