CREATE TABLE agentmesh_runs (
    run_id uuid PRIMARY KEY,
    token_digest bytea NOT NULL CHECK (octet_length(token_digest) = 32),
    snapshot jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished boolean NOT NULL DEFAULT false
);

CREATE INDEX agentmesh_runs_expiry_idx ON agentmesh_runs (expires_at);

CREATE TABLE agentmesh_run_events (
    run_id uuid NOT NULL REFERENCES agentmesh_runs (run_id) ON DELETE CASCADE,
    sequence integer NOT NULL CHECK (sequence > 0),
    event jsonb NOT NULL,
    PRIMARY KEY (run_id, sequence)
);
