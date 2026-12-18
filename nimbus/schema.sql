CREATE EXTENSION IF NOT EXISTS vector;

-- Таблицы HTTP-сервиса NimbusDesk.
CREATE SCHEMA IF NOT EXISTS domain;
CREATE TABLE IF NOT EXISTS domain.accounts (
    tenant_id text PRIMARY KEY, data jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS domain.statuses (
    region text, service_id text, data jsonb NOT NULL,
    PRIMARY KEY (region, service_id)
);
CREATE TABLE IF NOT EXISTS domain.tickets (
    ticket_id text PRIMARY KEY, owner_id text NOT NULL, tenant_id text NOT NULL,
    data jsonb NOT NULL, operation_id uuid UNIQUE
);

-- Текст и вектор одного фрагмента документа.
CREATE TABLE IF NOT EXISTS chunks (
    document_id text, version int, chunk_id int,
    title text NOT NULL, body text NOT NULL, source_kind text NOT NULL,
    embedding vector(1024) NOT NULL,
    PRIMARY KEY (document_id, version, chunk_id)
);
CREATE TABLE IF NOT EXISTS facts (
    owner_id text, key text, value text NOT NULL, version int NOT NULL,
    deleted boolean NOT NULL DEFAULT false, PRIMARY KEY (owner_id, key)
);
CREATE TABLE IF NOT EXISTS memory_index (
    owner_id text, key text, version int, embedding vector(1024) NOT NULL,
    PRIMARY KEY (owner_id, key)
);
CREATE TABLE IF NOT EXISTS dialogs (
    owner_id text, dialog text, PRIMARY KEY (owner_id, dialog)
);
CREATE TABLE IF NOT EXISTS requests (
    request_id uuid PRIMARY KEY, owner_id text NOT NULL, dialog text NOT NULL,
    state text NOT NULL, config jsonb NOT NULL, trace jsonb NOT NULL DEFAULT '[]',
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (owner_id, dialog) REFERENCES dialogs
);
CREATE TABLE IF NOT EXISTS messages (
    request_id uuid PRIMARY KEY REFERENCES requests,
    question text NOT NULL, answer text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS proposals (
    proposal_id uuid PRIMARY KEY, owner_id text NOT NULL, dialog text NOT NULL,
    draft jsonb NOT NULL, state text NOT NULL, confirmation_key text,
    ticket_id text, UNIQUE (owner_id, confirmation_key)
);
