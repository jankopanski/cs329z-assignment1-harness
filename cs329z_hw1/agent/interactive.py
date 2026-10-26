"""Problem 13: Interactive layer (confirm/auto approval policy, denial observations, steering)."""

from __future__ import annotations

from typing import Optional

from cs329z_hw1.types import AgentConfig, ToolCall, ToolResult, ToolSpec

NO_USER_REASON = "No interactive user is configured to approve this call."


def needs_approval(spec: ToolSpec, mode: str) -> bool:
    """In confirm mode, only tools with read_only=False need the user's approval."""
    return mode == "confirm" and not spec.read_only


def format_denial(tool_name: str, reason: str) -> str:
    """The tool_result content the model sees after a denied call."""
    reason = (reason or "").strip()
    if reason:
        end = "" if reason.endswith((".", "!", "?")) else "."
        head = f"The user denied this call to {tool_name}. Reason: {reason}{end}"
    else:
        head = f"The user denied this call to {tool_name} without giving a reason."
    return (
        f"{head} The call was not executed. Do not retry the same call; "
        "adapt your approach or ask the user how to proceed."
    )


def request_approval(call: ToolCall, config: AgentConfig) -> Optional[ToolResult]:
    """Ask ``config.user`` to approve ``call``. Return None if approved, or a 'denied' ToolResult.

    Fails safe: with no user configured, or if ``approve`` raises, the call is denied.
    """
    if config.user is None:
        return ToolResult(status="denied", content=format_denial(call.name, NO_USER_REASON))
    try:
        approval = config.user.approve(call)
    except Exception as exc:
        reason = f"Approval could not be obtained ({type(exc).__name__}: {exc})"
        return ToolResult(status="denied", content=format_denial(call.name, reason))
    if approval.approved:
        return None
    return ToolResult(status="denied", content=format_denial(call.name, approval.reason))


def poll_steering(config: AgentConfig, transcript: list[dict]) -> None:
    """Poll ``config.user.pending_message()`` once; append a returned message as a user event."""
    if config.user is None:
        return
    message = config.user.pending_message()
    if message is not None:
        transcript.append({"type": "user", "content": message})
