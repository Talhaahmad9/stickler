-- One row for every model request that got a reply, accepted or not.

create table model_calls (
    id bigint generated always as identity constraint model_calls_pkey primary key,
    key text not null constraint model_calls_key_hex check (key ~ '^[0-9a-f]{64}$'),
    prompt_name text not null constraint model_calls_prompt_not_blank check (prompt_name ~ '\S'),
    instructions_sha256 text not null
        constraint model_calls_instructions_hex check (instructions_sha256 ~ '^[0-9a-f]{64}$'),
    model_requested text not null,
    model_replied text not null,
    settings jsonb not null,
    input_tokens integer not null,
    output_tokens integer not null, -- the answer only, without thinking
    thinking_tokens integer not null,
    time_ms integer not null,
    result text not null constraint model_calls_result_known
        check (result in ('accepted', 'does_not_fit', 'cut_short', 'refused_or_empty')),
    raw_answer text not null,
    created_at timestamptz not null default now()
);

create index model_calls_reusable on model_calls (key, id desc) where result = 'accepted';
