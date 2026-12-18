"""Локальный OpenAI-совместимый HTTP API llama.cpp."""

import json
import os

import httpx

from .common import CONFIG

MODEL = CONFIG["model"]
LLM = os.environ["LLM_URL"]
EMBED = os.environ["EMBED_URL"]


async def embed(text):
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            f"{EMBED}/embeddings",
            json={
                "model": MODEL["embedding"],
                "input": text,
            },
        )
        response.raise_for_status()
        return response.json()["data"][0]["embedding"]


def payload(stage, context):
    return {
        "model": MODEL["name"],
        "temperature": MODEL["temperature"],
        "max_tokens": MODEL["max_tokens"],
        "messages": [
            {"role": "system", "content": CONFIG["prompts"][stage]},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
    }


async def plan(context):
    body = payload("plan", context)
    body["response_format"] = {"type": "json_object"}
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(f"{LLM}/chat/completions", json=body)
        response.raise_for_status()
        return json.loads(response.json()["choices"][0]["message"]["content"])


async def answer(context):
    body = payload("answer", context)
    body["stream"] = True
    async with httpx.AsyncClient(timeout=60) as client:
        async with client.stream("POST", f"{LLM}/chat/completions", json=body) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                if line == "data: [DONE]":
                    return
                choice = json.loads(line[6:])["choices"][0]
                if choice.get("finish_reason") == "length":
                    raise RuntimeError("output_limit")
                if text := choice["delta"].get("content"):
                    yield text
    raise RuntimeError("incomplete_stream")
