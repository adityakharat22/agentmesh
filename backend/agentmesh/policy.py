from typing import Literal

PolicyCode = Literal["policy_denied", "token_budget_exhausted"]
MAX_MODEL_MESSAGE_BYTES = 16 * 1024
MAX_HANDOFF_ARTIFACT_BYTES = 16 * 1024


class PolicyFailure(Exception):
    """A terminal run failure with a message safe for execution events and clients."""

    def __init__(self, code: PolicyCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def require_text_size(text: str, limit: int, label: str) -> int:
    if len(text) > limit:
        raise PolicyFailure("policy_denied", f"The {label} exceeded its size limit.")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise PolicyFailure("policy_denied", f"The {label} contained invalid text.") from None
    if size > limit:
        raise PolicyFailure("policy_denied", f"The {label} exceeded its size limit.")
    return size
