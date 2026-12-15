-- Dense embeddings: one column per embedding profile on chunks, each with an HNSW index (cosine distance).
-- They live on chunks so the row-level security policy (Day 43) and a filtered HNSW scan work on one table,
-- without a join. A typed column also checks the dimension: a vector of the wrong length is rejected.

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

-- Which model filled each column, so a model update or a new input format re-embeds everything.
CREATE TABLE embedding_models (
    profile      TEXT PRIMARY KEY,
    provider     TEXT NOT NULL,
    model        TEXT NOT NULL,
    dimensions   INTEGER NOT NULL CHECK (dimensions > 0),
    version      TEXT NOT NULL,
    input_format TEXT NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE chunks
    ADD COLUMN embedding_bge_m3 vector(1024),
    ADD COLUMN embedding_openai_3_small vector(1536);

CREATE INDEX chunks_embedding_bge_m3 ON chunks USING hnsw (embedding_bge_m3 vector_cosine_ops);
CREATE INDEX chunks_embedding_openai_3_small ON chunks USING hnsw (embedding_openai_3_small vector_cosine_ops);
