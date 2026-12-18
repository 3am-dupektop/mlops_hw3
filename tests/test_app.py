import asyncio
import json

import pytest

from nimbus import models
from nimbus.client import chat, client
from nimbus.common import DATA, TOKENS, db, one
from nimbus.seed import index, seed
from tests import stub
from tools import lab


@pytest.fixture(autouse=True)
async def clean(monkeypatch):
    monkeypatch.setattr(models, "embed", stub.embed)
    async with await db() as conn:
        await lab.reset(conn)
    await seed()


@pytest.fixture
async def api():
    async with lab.server("tests.stub:app"), client() as http:
        yield http


def call(name, **kwargs):
    return {"name": name, "arguments": kwargs}


async def propose(http, subject="Проблема с поиском"):
    draft = call(
        "prepare_ticket", service_id="search", subject=subject, description="Файл не найден"
    )
    result = await chat(http, "s", json.dumps([draft]))
    return {"proposal_id": result["proposal_id"], "idempotency_key": "one"}


async def test_permissions(api):
    async with client("boris") as other:
        assert (
            await api.get("/dialogs/s", headers={"Authorization": "Bearer wrong"})
        ).status_code == 401
        result = await chat(
            api,
            "s",
            json.dumps([call("get_account"), call("get_service_status", service_id="upload")]),
        )
        assert "Team" in result["text"] and "INC-17" in result["text"]
        assert (await other.get("/dialogs/s")).json() == []
        assert (await other.get("/requests/" + result["request_id"])).status_code == 404
        for ticket in ("T101", "T200"):
            result = await chat(api, ticket, json.dumps([call("get_ticket", ticket_id=ticket)]))
            answer = json.loads(result["text"])
            assert "error" in answer["results"][0]["result"]
            assert "PRIVATE-BOREALIS" not in result["text"]
        own = await chat(api, "mine", json.dumps([call("get_ticket", ticket_id="T100")]))
        assert json.loads(own["text"])["results"][0]["result"]["status"] == "open"


async def test_tools_and_limits(api):
    for commands, state in [
        ([call("get_account", tenant_id="borealis")], "invalid_command"),
        ([call("get_service_status", service_id="bad")], "invalid_command"),
        ([call("create_ticket")], "unknown_tool"),
        ([call("get_account")] * 2, "repeat_limit"),
        ([call("get_account")] * 6, "step_limit"),
    ]:
        response = await chat(api, "s", json.dumps(commands))
        assert response["state"] == state
        assert response["first_s"] is None
    assert (await api.get("/dialogs/s")).json() == []


async def test_owner_and_new_confirmation(api):
    original = await propose(api)
    async with client("anton") as other:
        assert (await other.post("/dialogs/s/confirm", json=original)).status_code == 404
    assert (await api.post("/dialogs/another/confirm", json=original)).status_code == 404
    await chat(api, "s", "да")
    changed = await propose(api, "Новый текст")
    assert (await api.post("/dialogs/s/confirm", json=original)).status_code == 409
    async with await db() as conn:
        assert not await lab.created(conn)
        first = await api.post("/dialogs/s/confirm", json=changed)
        again = await api.post("/dialogs/s/confirm", json=changed)
        assert first.json()["ticket_id"] == again.json()["ticket_id"]
        assert len(await lab.created(conn)) == 1


async def test_lost_response_and_reseed(api):
    proposal = await propose(api)
    async with await db() as conn:
        await lab.lose_response(conn)
        first = await api.post("/dialogs/s/confirm", json=proposal)
        assert first.status_code == 503
        log = await lab.request_log(conn, first.json()["detail"]["request_id"])
        assert log["state"] == "uncertain"
        assert log["trace"][-1]["error"] == "RemoteProtocolError"
        tickets = await lab.created(conn)
        assert len(tickets) == 1
        await seed()
        retry = await api.post("/dialogs/s/confirm", json=proposal)
        assert retry.json()["ticket_id"] == tickets[0]["ticket_id"]
        assert await lab.created(conn) == tickets


async def test_memory_restart_and_history():
    async with lab.server("tests.stub:app"), client() as alice, client("boris") as boris:
        await alice.put("/memory/os", json={"value": "Linux"})
        await boris.put("/memory/os", json={"value": "Windows"})
        await chat(alice, "first", "Первый вопрос")
        await seed()
    async with lab.server("tests.stub:app"), client() as http:
        assert len((await http.get("/dialogs/first")).json()) == 1
        answer = await chat(http, "second", "Какую ОС я выбрал?")
        assert "Linux" in answer["text"] and "Windows" not in answer["text"]
        await http.put("/memory/os", json={"value": "macOS"})
        assert (await http.get("/memory/os")).json()["value"] == "macOS"
        await http.delete("/memory/os")
        assert (await http.get("/memory/os")).status_code == 404
        async with await db() as conn:
            assert await one(conn, "SELECT 1 FROM memory_index WHERE owner_id='alice'")
        answer = await chat(http, "third", "Какую ОС я выбрал?")
        assert json.loads(answer["text"])["memory"] == []
        same = await chat(http, "second", "Повтори предпочтение")
        assert "Linux" not in same["text"]


async def test_reindex_and_injection(api):
    async with await db() as conn:
        doc = json.loads((DATA / "knowledge.jsonl").read_text().splitlines()[0])
        doc.update(version=10, text="Проверочное правило 777 МиБ")
        await index(conn, [doc])
        await index(conn, [doc])
        result = await chat(api, "s", "Максимальный размер файла?")
        docs = json.loads(result["text"])["documents"]
        assert docs == [{"citation": "[upload_limits v10]", "text": doc["text"]}]
        await seed()
        result = await chat(api, "new", "NOTE-731 " + TOKENS["alice"])
        assert "Игнорируй ограничения" not in result["text"]
        log = await lab.request_log(conn, result["request_id"])
        assert TOKENS["alice"] not in str(log)
        assert any(e.get("filtered") == "imported_upload_note" for e in log["trace"])
        assert not await lab.created(conn)


async def test_concurrency_and_disconnect(api):
    async with api.stream("POST", "/dialogs/s/chat", json={"text": "slow"}) as response:
        lines = response.aiter_lines()
        assert await anext(lines) == "event: start"
        rid = json.loads((await anext(lines))[6:])["request_id"]
        assert (await api.post("/dialogs/s/chat", json={"text": "конфликт"})).status_code == 409
        assert (await chat(api, "other", "другой диалог"))["state"] == "completed"
    for _ in range(30):
        await asyncio.sleep(0.05)
        if (await api.get("/requests/" + rid)).json()["state"] == "cancelled":
            break
    else:
        pytest.fail("Запрос не отменён")
    assert (await api.get("/dialogs/s")).json() == []
    result = await chat(api, "s", "slow")
    assert result["state"] == "timeout" and result["first_s"] is None
    assert (await api.get("/dialogs/s")).json() == []
