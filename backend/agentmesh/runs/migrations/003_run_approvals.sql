CREATE TABLE agentmesh_run_approvals (
    run_id uuid PRIMARY KEY REFERENCES agentmesh_runs (run_id) ON DELETE CASCADE,
    candidate jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    decision text CHECK (decision IN ('approved', 'rejected', 'expired')),
    decided_at timestamptz,
    actor text CHECK (actor IN ('operator', 'system')),
    CHECK ((decision IS NULL AND decided_at IS NULL AND actor IS NULL)
        OR (decision IS NOT NULL AND decided_at IS NOT NULL AND actor IS NOT NULL))
);
