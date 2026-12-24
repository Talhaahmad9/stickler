-- The --again run of each method that has started and not yet been saved. Its
-- answers are those in model_calls from started_at on.

create table unfinished_runs (
    method text constraint unfinished_runs_pkey primary key,
    started_at timestamptz not null default now()
);
