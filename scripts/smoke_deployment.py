import argparse
import json
from time import monotonic, sleep

import httpx


def wait_for_api(client: httpx.Client, timeout: float) -> float:
    started = monotonic()
    while monotonic() - started < timeout:
        remaining = timeout - (monotonic() - started)
        try:
            response = client.get("/health", timeout=min(10, remaining))
            if response.is_success and response.json() == {"status": "ok"}:
                return monotonic() - started
        except (httpx.RequestError, ValueError):
            pass
        sleep(max(0, min(3, timeout - (monotonic() - started))))
    raise RuntimeError("The API health endpoint did not become ready.")


def read_events(
    client: httpx.Client, path: str, headers: dict[str, str], limit: int | None = None
) -> list[dict]:
    events: list[dict] = []
    data: list[str] = []
    event_id: str | None = None
    with client.stream("GET", f"{path}/events", headers=headers) as response:
        response.raise_for_status()
        if not response.headers["content-type"].startswith("text/event-stream"):
            raise RuntimeError("The run endpoint did not return an SSE stream.")
        if response.headers.get("access-control-allow-origin") != headers["Origin"]:
            raise RuntimeError("The API did not allow the dashboard origin for SSE.")
        for line in response.iter_lines():
            if line.startswith("id:"):
                event_id = line.removeprefix("id:").strip()
            elif line.startswith("data:"):
                data.append(line.removeprefix("data:").lstrip())
            elif not line and data:
                event = json.loads("\n".join(data))
                if event_id != str(event["sequence"]):
                    raise RuntimeError("The SSE ID did not match the event sequence.")
                events.append(event)
                data.clear()
                event_id = None
                if event["type"] in {"run_failed", "run_succeeded"} or len(events) == limit:
                    break
    return events


def smoke(client: httpx.Client, origin: str) -> None:
    headers = {"Origin": origin}
    workflows = client.get("/api/v1/workflows", headers=headers)
    workflows.raise_for_status()
    if workflows.headers.get("access-control-allow-origin") != origin:
        raise RuntimeError("The API did not allow the dashboard origin.")
    workflow = next(item for item in workflows.json() if item["mode"] == "fixture")
    launch = client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "workflow_id": workflow["id"],
            "workflow_version": workflow["version"],
            "sample_id": workflow["sample_id"],
        },
    )
    launch.raise_for_status()
    if launch.status_code != 202:
        raise RuntimeError("Expected an accepted run.")
    created = launch.json()
    path = f"/api/v1/runs/{created['run_id']}"
    if client.get(path).status_code != 404:
        raise RuntimeError("The run snapshot was accessible without authorization.")

    preflight = client.options(
        f"{path}/events",
        headers={
            **headers,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, Last-Event-ID",
        },
    )
    preflight.raise_for_status()
    if preflight.headers.get("access-control-allow-origin") != origin:
        raise RuntimeError("The API did not allow the reconnect preflight.")

    authorized = {**headers, "Authorization": f"Bearer {created['access_token']}"}
    first = read_events(client, path, authorized, limit=3)
    if len(first) != 3:
        raise RuntimeError("The initial stream did not deliver three events.")
    cursor = first[-1]["sequence"]
    rest = read_events(client, path, {**authorized, "Last-Event-ID": str(cursor)})
    events = first + rest
    if [event["sequence"] for event in events] != list(range(1, len(events) + 1)):
        raise RuntimeError("Resuming the stream lost or duplicated events.")
    if events[-1]["type"] != "run_succeeded":
        raise RuntimeError("The fixture run did not finish successfully.")
    if not any(event["type"] == "tool_completed" for event in events):
        raise RuntimeError("The stream is missing the catalog tool event.")

    result = client.get(path, headers=authorized)
    result.raise_for_status()
    snapshot = result.json()
    citations = {source["source_id"] for source in snapshot["sources"]}
    if snapshot["status"] != "succeeded" or citations != {"cache-aside", "write-through"}:
        raise RuntimeError("The reviewed brief did not contain the expected citations.")
    print(f"Fixture completed with {len(events)} events, replay after event {cursor}, and two citations.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test the AgentMesh fixture API.")
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--origin", required=True, help="Exact origin of the dashboard.")
    parser.add_argument("--ready-timeout", default=90, type=float)
    args = parser.parse_args()
    if args.ready_timeout <= 0:
        parser.error("--ready-timeout must be positive")

    with httpx.Client(base_url=args.api_url.rstrip("/"), timeout=20) as client:
        elapsed = wait_for_api(client, args.ready_timeout)
        print(f"API health check passed after {elapsed:.1f}s.")
        smoke(client, args.origin.rstrip("/"))


if __name__ == "__main__":
    main()
