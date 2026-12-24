-- One row for each scoring run, and one for each line it looked at. No foreign
-- keys to the contracts, so loading them again never touches a run.

create table runs (
    id bigint generated always as identity constraint runs_pkey primary key,
    method text not null constraint runs_method_not_blank check (method ~ '\S'),
    instructions_sha256 text not null
        constraint runs_instructions_hex check (instructions_sha256 ~ '^[0-9a-f]{64}$'),
    model text not null,
    settings jsonb not null,
    totals jsonb not null, -- [label, value] pairs, in the order printed
    created_at timestamptz not null default now()
);

create table findings (
    run_id bigint not null constraint findings_run_fkey references runs (id) on delete cascade,
    source text not null constraint findings_source_known check (source in ('invoice', 'hard')),
    ref text not null, -- an invoice number or a hard line's ID
    line_number integer not null constraint findings_line_from_1 check (line_number >= 1),
    -- The clauses the method ranked for the line, best first. Null means all of
    -- those in force, in no order; empty means the line was never asked about.
    shown text[],
    outcome text not null constraint findings_outcome_known
        check (outcome in ('matches', 'overcharge', 'needs_review')),
    reason text,
    clause_id text,
    quote text,
    agreed_amount numeric,
    overcharge numeric,
    constraint findings_pkey primary key (run_id, source, ref, line_number)
);
