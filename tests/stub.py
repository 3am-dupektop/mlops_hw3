"""Только для автотестов. Команды задаёт тест, ответ показывает контекст модели."""

import asyncio
import json

from nimbus import models
from nimbus.api import app as app
from nimbus.common import CONFIG, LAB


async def embed(text):
    return [1.0] + [0.0] * 1023


async def plan(context):
    text = context["question"]
    return {"calls": json.loads(text) if text.startswith("[") else []}


async def answer(context):
    if context["question"] == "slow":
        yield " "
        await asyncio.sleep(10)
    yield json.dumps(context, ensure_ascii=False)


if not LAB:
    raise RuntimeError("Имитатор доступен только на тестовом стенде")
CONFIG["runtime"]["timeout"] = 2
models.embed = embed
models.plan = plan
models.answer = answer
