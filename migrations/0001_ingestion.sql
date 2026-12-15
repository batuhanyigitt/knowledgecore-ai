-- Documents and chunks as ingestion writes them.
-- Embeddings (Day 34), full-text search (Day 37) and row-level security (Day 43) come in later migrations.

CREATE TABLE tenants (
    id   TEXT PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9-]*$'),
    name TEXT NOT NULL
);

CREATE TABLE documents (
    tenant_id      TEXT NOT NULL REFERENCES tenants (id),
    doc_id         TEXT NOT NULL,
    title          TEXT NOT NULL,
    access_level   TEXT NOT NULL,
    access_rank    SMALLINT NOT NULL,
    format         TEXT NOT NULL CHECK (format IN ('md', 'pdf')),
    language       TEXT NOT NULL CHECK (language ~ '^[a-z]{2}$'),
    doc_type       TEXT NOT NULL,
    version        TEXT NOT NULL,
    effective_date DATE NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('active', 'superseded')),
    superseded_by  TEXT,
    valid_until    DATE,
    canary         TEXT,
    source_path    TEXT NOT NULL,
    checksum       TEXT NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),     -- SHA-256 of the file
    fingerprint    TEXT NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),  -- file + metadata + chunker
    chunker        TEXT NOT NULL,
    page_count     INTEGER NOT NULL CHECK (page_count > 0),
    chunk_count    INTEGER NOT NULL CHECK (chunk_count >= 0),
    ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, doc_id),
    -- Target of the chunks foreign key below, so a chunk's copies cannot drift from its document.
    UNIQUE (tenant_id, doc_id, access_rank, status),
    CHECK ((access_level, access_rank) IN (('public', 0), ('support_agent', 1), ('internal', 2))),
    -- Every non-public document has a canary; no public document has one.
    CHECK ((access_level = 'public') = (canary IS NULL))
);

CREATE TABLE chunks (
    id           TEXT PRIMARY KEY,
    tenant_id    TEXT NOT NULL,
    doc_id       TEXT NOT NULL,
    -- Copied from the document so the row-level security policy needs no join.
    access_rank  SMALLINT NOT NULL,
    status       TEXT NOT NULL,
    language     TEXT NOT NULL,
    page         INTEGER NOT NULL CHECK (page > 0),
    ordinal      INTEGER NOT NULL CHECK (ordinal > 0),
    heading      TEXT NOT NULL,
    text         TEXT NOT NULL CHECK (text <> ''),
    content_hash TEXT NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    -- The copies above follow the document: changing its access level or status updates every chunk.
    FOREIGN KEY (tenant_id, doc_id, access_rank, status)
        REFERENCES documents (tenant_id, doc_id, access_rank, status)
        ON UPDATE CASCADE ON DELETE CASCADE,
    UNIQUE (tenant_id, doc_id, page, ordinal),
    -- Chunk ids are derived, never invented: oakline-returns-policy#p1-c3
    CHECK (id = doc_id || '#p' || page || '-c' || ordinal)
);

CREATE TABLE ingest_runs (
    id             BIGSERIAL PRIMARY KEY,
    started_at     TIMESTAMPTZ NOT NULL,
    finished_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    tenants        TEXT[] NOT NULL,
    chunker        TEXT NOT NULL,
    documents_seen INTEGER NOT NULL,
    added          INTEGER NOT NULL,
    changed        INTEGER NOT NULL,
    unchanged      INTEGER NOT NULL,
    removed        INTEGER NOT NULL,
    chunks_written INTEGER NOT NULL,
    chunks_deleted INTEGER NOT NULL
);
