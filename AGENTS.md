# AgentMesh development instructions

## Scope and approval

- Read [PROJECT_SPEC.md](PROJECT_SPEC.md), [ROADMAP.md](ROADMAP.md), and [PROGRESS.md](PROGRESS.md) before editing application code.
- Work on one numbered roadmap step per approval. Before implementation, explain the concept, its purpose, the relevant architecture decisions, and the files to be created or modified.
- After implementation, explain the important logic and data flow. Run relevant checks and report what passed, what failed, and what could not be verified. Include interview questions after major modules and skip basic Python syntax explanations.
- Update [PROGRESS.md](PROGRESS.md) after every successfully completed step. Record the date, changes, verification, decisions, remaining limitations, and review status.
- Pause for the maintainer's explicit approval before starting the next numbered step.

## Engineering standards

- Keep the FastAPI backend a modular monolith. Keep HTTP handlers thin, isolate external services behind the modules that use them, and validate untrusted input at boundaries.
- Use current stable APIs compatible with Python 3.12 and the chosen Node runtime. Introduce dependencies when a step needs them. Prefer small, readable changes and cover behavior that can regress.
- Use deterministic model doubles and fixtures for routine tests. Make live Groq checks explicit and bounded. Report measurements with their workload, sample count, and environment.
- Keep configuration and tooling aligned with the version in scope. Update the specification and roadmap when plans change and the README when setup or usage changes.

## Cost and secrets

- Use free plans and local tools. Check current plan terms and limits before provisioning. Keep public demo runs within bounded resource use and avoid billing-enabled capacity.
- Keep credentials server-side and outside version control. Environment examples may contain placeholders only. Never put secrets in logs, traces, event payloads, or browser bundles.
- Treat model output and tool results as untrusted data. Enforce tool permissions in backend code and require approval before executing sensitive actions when that feature is introduced.
