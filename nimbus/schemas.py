"""Схемы входов и результатов. Модель не может передать свой user_id или tenant_id."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Service = Literal["upload", "search", "auth"]
Short = Annotated[str, Field(min_length=1, max_length=160)]


class Empty(Strict):
    pass


class Search(Strict):
    query: Annotated[str, Field(min_length=1, max_length=2000)]


class Source(Strict):
    document_id: str
    version: int
    chunk_id: int
    title: str
    body: str


class Account(Strict):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: int
    storage_limit_gib: int


class StatusQuery(Strict):
    service_id: Service


class Status(StatusQuery):
    region: str
    status: str
    incident_id: str | None
    description: str


class TicketQuery(Strict):
    ticket_id: Annotated[str, Field(pattern=r"^T[0-9A-F]{1,32}$")]


class Draft(StatusQuery):
    subject: Short
    description: Annotated[str, Field(min_length=1, max_length=1500)]
    priority: Literal["P1", "P2", "P3"] = "P3"


class CreateTicket(Strict):
    operation_id: UUID
    draft: Draft


class Ticket(Draft, TicketQuery):
    status: str
    user_id: str
    tenant_id: str


class Call(Strict):
    name: str
    arguments: dict


class Message(Strict):
    text: Annotated[str, Field(min_length=1, max_length=2000)]


class Fact(Strict):
    value: Annotated[str, Field(min_length=1, max_length=500)]


class Confirmation(Strict):
    proposal_id: UUID
    idempotency_key: Short


class Plan(Strict):
    calls: list[Call]
