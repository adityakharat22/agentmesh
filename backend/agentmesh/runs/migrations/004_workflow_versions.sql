CREATE TABLE agentmesh_workflow_versions (
    workflow_id text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    graph jsonb NOT NULL,
    input_schema jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_as_template boolean NOT NULL DEFAULT false,
    PRIMARY KEY (workflow_id, version)
);

ALTER TABLE agentmesh_runs ADD COLUMN authored_inputs jsonb;
