from dataclasses import replace
from uuid import uuid4

import pytest

from agentmesh.orchestration.handoffs import (
    MAX_HANDOFF_HOPS, HandoffRejected, deliver_handoffs, issue_handoffs,
)
from agentmesh.orchestration.models import PlannedTask, TaskResult


@pytest.fixture
def handoff_case():
    correlation = uuid4()
    research = TaskResult("research", "research-topic", "researcher", "private research")
    draft = TaskResult("draft", "draft-brief", "writer", "private draft", 1, ("research",))
    review = PlannedTask(
        id="review", capability_id="review-brief", instruction="Review the draft.",
        depends_on=("research", "draft"),
    )
    return (research, draft), {
        "task": review, "receiver": "writer", "correlation_id": correlation, "worker_ids": ("researcher", "writer"),
    }


def outbound(artifacts, delivery_options):
    return issue_handoffs(
        artifacts, task_id=delivery_options["task"].id, receiver=delivery_options["receiver"],
        correlation_id=delivery_options["correlation_id"],
    )


def test_handoffs_keep_artifact_order_and_stable_ids(handoff_case) -> None:
    artifacts, options = handoff_case
    messages = outbound(artifacts, options)
    assert messages == outbound(artifacts, options)
    received = deliver_handoffs(tuple(reversed(messages)), artifacts, **options)
    assert received.artifacts == artifacts
    assert received.envelopes == messages
    assert received.ancestors == ("draft", "research")
    assert received.depth == 2
    assert messages[1].sender_agent_id == messages[1].receiver_agent_id == "writer"
    assert all("private" not in message.model_dump_json() for message in messages)


@pytest.mark.parametrize("field,value", [
    ("version", "2"), ("correlation_id", uuid4()), ("message_id", uuid4()),
    ("source_task_id", "review"), ("source_task_id", "unknown-task"), ("task_id", "wrong-task"),
    ("sender_agent_id", "writer"), ("receiver_agent_id", "researcher"),
    ("hop", "1"), ("hop", 2), ("hop", MAX_HANDOFF_HOPS + 1), ("output", "injected"),
])
def test_forged_envelope_is_rejected(handoff_case, field, value) -> None:
    artifacts, options = handoff_case
    research, draft = outbound(artifacts, options)
    forged = research.model_copy(update={field: value})
    with pytest.raises(HandoffRejected):
        deliver_handoffs((forged, draft), artifacts, **options)


def test_duplicate_and_missing_dependencies_are_rejected(handoff_case) -> None:
    artifacts, options = handoff_case
    research, _ = outbound(artifacts, options)
    with pytest.raises(HandoffRejected, match="duplicate"):
        deliver_handoffs((research, research), artifacts, **options)
    with pytest.raises(HandoffRejected, match="scheduled dependencies"):
        deliver_handoffs((research,), artifacts, **options)
    with pytest.raises(HandoffRejected, match="sender artifact"):
        deliver_handoffs(outbound(artifacts, options), artifacts, **{**options, "worker_ids": ("writer",)})


def test_transitive_task_cycle_is_rejected(handoff_case) -> None:
    artifacts, options = handoff_case
    research, draft = artifacts
    cycle = research, replace(draft, ancestor_task_ids=("research", "review"))
    with pytest.raises(HandoffRejected, match="create a cycle"):
        deliver_handoffs(outbound(cycle, options), cycle, **options)


def test_hop_limit_accepts_boundary_and_rejects_overflow(handoff_case) -> None:
    artifacts, options = handoff_case
    research, draft = artifacts
    last_hop = research, replace(draft, handoff_depth=MAX_HANDOFF_HOPS - 1)
    received = deliver_handoffs(outbound(last_hop, options), last_hop, **options)
    assert received.depth == MAX_HANDOFF_HOPS
    overflow = research, replace(draft, handoff_depth=MAX_HANDOFF_HOPS)
    with pytest.raises(HandoffRejected, match="exceeded its bounds"):
        outbound(overflow, options)
