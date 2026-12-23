-- "~ '\S'" means: not blank.

create table contracts (
    id text constraint contracts_pkey primary key
        constraint contracts_id_not_blank check (id ~ '\S'),
    supplier text not null constraint contracts_supplier_not_blank check (supplier ~ '\S'),
    customer text not null constraint contracts_customer_not_blank check (customer ~ '\S'),
    valid_from date not null,
    valid_to date,
    constraint contracts_ends_after_start check (valid_to >= valid_from)
);

create table documents (
    file text constraint documents_pkey primary key
        constraint documents_file_not_blank check (file ~ '\S'),
    contract_id text not null constraint documents_contract_fkey references contracts (id),
    kind text not null constraint documents_kind_known check (kind in ('contract', 'amendment')),
    valid_from date not null,
    page_count integer not null constraint documents_has_pages check (page_count >= 1),
    sha256 text not null constraint documents_sha256_hex check (sha256 ~ '^[0-9a-f]{64}$'),
    constraint documents_contract_file_key unique (contract_id, file)
);

create table clauses (
    id text constraint clauses_pkey primary key
        constraint clauses_id_not_blank check (id ~ '\S'),
    contract_id text not null,
    document text not null,
    number text not null constraint clauses_number_not_blank check (number ~ '\S'),
    heading text not null constraint clauses_heading_not_blank check (heading ~ '\S'),
    page integer not null constraint clauses_page_from_1 check (page >= 1),
    text text not null constraint clauses_text_not_blank check (text ~ '\S'),
    valid_from date not null,
    valid_to date,
    replaces text,
    constraint clauses_ends_after_start check (valid_to >= valid_from),
    constraint clauses_number_once_per_contract unique (contract_id, number),
    constraint clauses_contract_id_key unique (contract_id, id),
    constraint clauses_document_of_contract_fkey
        foreign key (contract_id, document) references documents (contract_id, file),
    constraint clauses_replaces_same_contract_fkey
        foreign key (contract_id, replaces) references clauses (contract_id, id),
    constraint clauses_not_replacing_itself check (replaces <> id),
    -- Checked at commit, so a reload can move a "replaces" between two rows.
    constraint clauses_replaced_once unique (replaces) deferrable initially deferred
);
