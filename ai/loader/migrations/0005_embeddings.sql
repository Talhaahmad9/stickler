-- pgvector goes in public, and is always named in full (public.vector,
-- operator(public.<=>)), because the tests use a schema of their own.

create extension if not exists vector with schema public;

-- `form` is how the clause was written out, `text_sha256` the hash of that text:
-- a clause whose text changes is embedded again.
create table clause_embeddings (
    clause_id text not null
        constraint clause_embeddings_clause_fkey references clauses (id),
    model text not null,
    form text not null,
    text_sha256 text not null
        constraint clause_embeddings_sha_hex check (text_sha256 ~ '^[0-9a-f]{64}$'),
    embedding public.vector(768) not null,
    constraint clause_embeddings_pkey primary key (clause_id, model, form)
);

create table line_embeddings (
    text_sha256 text not null
        constraint line_embeddings_sha_hex check (text_sha256 ~ '^[0-9a-f]{64}$'),
    model text not null,
    embedding public.vector(768) not null,
    constraint line_embeddings_pkey primary key (text_sha256, model)
);

-- What was sent to the embedding model, by the day in Pacific time, which is when
-- Google's daily limit resets. `refused`: Google said that day is used up.
create table embedding_usage (
    day date constraint embedding_usage_pkey primary key,
    texts integer not null,
    requests integer not null,
    refused boolean not null default false
);
