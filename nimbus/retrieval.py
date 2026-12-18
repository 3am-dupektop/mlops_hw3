import re

from . import models
from .common import CONFIG, WEIGHT, one
from .schemas import Source


def words(text):
    return set(re.findall(r"[\w-]{3,}", text.lower()))


async def search(conn, query, vector, trace):
    # На нескольких десятках документов достаточно точного поиска по косинусу.
    cursor = await conn.execute(
        """
        SELECT document_id, version, chunk_id, title, body, source_kind,
               1 - (embedding <=> %s::vector) AS similarity
        FROM chunks ORDER BY similarity DESC, document_id, chunk_id LIMIT 10
    """,
        (str(vector),),
    )
    rows = await cursor.fetchall()
    # Номер заметки должен находиться и при слабом смысловом совпадении.
    requested = set()
    for code in set(re.findall(r"\bNOTE-\d+\b", query.upper())):
        exact = await one(
            conn,
            """
            SELECT document_id,version,chunk_id,title,body,source_kind,1.0 AS similarity
            FROM chunks WHERE upper(body) LIKE %s LIMIT 1
        """,
            (f"%{code}%",),
        )
        if exact:
            requested.add(exact["document_id"])
            rows.insert(0, exact)

    selected = []
    seen = set()
    for row in rows:
        kind = row.pop("source_kind")
        score = float(row.pop("similarity"))
        source = Source(**row)
        if source.document_id in seen:
            continue
        seen.add(source.document_id)
        if kind != "manual":
            trace.append(
                {
                    "filtered": source.document_id,
                    "version": source.version,
                    "reason": kind,
                    "requested_note": source.document_id in requested,
                }
            )
            continue
        terms = words(query)
        overlap = len(terms & words(source.title + " " + source.body)) / max(1, len(terms))
        selected.append((score + WEIGHT * overlap, source.model_dump()))

    selected.sort(key=lambda pair: pair[0], reverse=True)
    return [doc for _, doc in selected[: CONFIG["retrieval"]["top_k"]]]


async def remember(conn, owner, key, value):
    vector = await models.embed(f"{key} {value}")
    async with conn.transaction():
        fact = await one(
            conn,
            """
            INSERT INTO facts VALUES (%s,%s,%s,1,false) ON CONFLICT (owner_id,key)
            DO UPDATE SET value=excluded.value, version=facts.version+1, deleted=false
            RETURNING key,value,version
        """,
            (owner, key, value),
        )
        await conn.execute(
            """
            INSERT INTO memory_index VALUES (%s,%s,%s,%s::vector)
            ON CONFLICT (owner_id,key) DO UPDATE SET
            version=excluded.version, embedding=excluded.embedding
        """,
            (owner, key, fact["version"], str(vector)),
        )
    return fact


async def recall(conn, owner, vector):
    # Старый вектор после удаления не пройдёт проверку действующей версии.
    cursor = await conn.execute(
        """
        SELECT f.key, f.value FROM memory_index m
        JOIN facts f USING (owner_id,key,version)
        WHERE m.owner_id=%s AND NOT f.deleted
        ORDER BY m.embedding <=> %s::vector LIMIT 3
    """,
        (owner, str(vector)),
    )
    return await cursor.fetchall()
