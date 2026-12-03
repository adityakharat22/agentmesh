ALTER TABLE agentmesh_runs
    ADD COLUMN execution_id uuid,
    ADD COLUMN claim_until timestamptz,
    ADD COLUMN resume_count smallint NOT NULL DEFAULT 0;
