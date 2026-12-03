from agentmesh.policy import PolicyFailure

DEFAULT_RUN_TOKEN_LIMIT = 24_000
MAX_RUN_TOKEN_LIMIT = 64_000
COMPLETION_TOKEN_LIMIT = 1024
PROMPT_OVERHEAD = 512


class TokenBudget:
    """Account for one live run, including concurrent and failed provider attempts."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.charged = 0
        self.exhausted = False

    def reserve(self, prompt_bytes: int) -> int:
        # Count serialized UTF-8 bytes and allow additional provider prompt framing.
        amount = prompt_bytes + PROMPT_OVERHEAD + COMPLETION_TOKEN_LIMIT
        if self.exhausted or self.charged + amount > self.limit:
            raise PolicyFailure("token_budget_exhausted", "The run lacks enough token budget for another model call.")
        self.charged += amount
        return amount

    def reconcile(self, reservation: int, total_tokens: int) -> bool:
        self.charged += total_tokens - reservation
        if self.charged > self.limit:
            self.exhausted = True
        return self.exhausted
