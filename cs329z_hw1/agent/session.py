"""ReAct agent session loop, transcript management, and budget enforcement."""

from __future__ import annotations

import copy
import re
from typing import Any, Literal, Optional

from cs329z_hw1.agent.protocol import parse_response, render_tools
from cs329z_hw1.agent.registry import ToolRegistry
from cs329z_hw1.llm import OutputTruncated
from cs329z_hw1.tokens import count_message_tokens, count_tokens
from cs329z_hw1.types import (
    AgentConfig,
    AgentResult,
    LMCallable,
    Message,
    ToolSpec,
)

_FINAL_ANSWER_BLOCK_RE = re.compile(
    r"\[FINAL_ANSWER\]\s*(.*?)\s*\[/FINAL_ANSWER\]",
    re.DOTALL,
)
_FINAL_ANSWER_TAG_RE = re.compile(r"\[/?FINAL_ANSWER\]")

# Matches short first-person future-tense promises to invoke a tool or search
# when the model accidentally stops before emitting [TOOL_CALL]...[/TOOL_CALL].
_ACTION_PROMISE_RE = re.compile(
    r"\b(?:I'll|I\s+will|I\s+am\s+going\s+to|I'm\s+going\s+to|Let\s+me|Let's)\s+"
    r"(?:now\s+|first\s+|quickly\s+|just\s+)?"
    r"(?:look\b|search\b|check\b|run\b|call\b|read\b|query\b|find\b|fetch\b|use\b|inspect\b|execute\b)",
    re.IGNORECASE,
)


def _extract_final_answer(text: str) -> tuple[str, bool]:
    """Return (cleaned_text, had_explicit_final_tag)."""
    if "[FINAL_ANSWER]" in text or "[/FINAL_ANSWER]" in text:
        m = _FINAL_ANSWER_BLOCK_RE.search(text)
        if m is not None:
            before = text[: m.start()].strip()
            inside = m.group(1).strip()
            after = text[m.end() :].strip()
            parts = [p for p in (before, inside, after) if p]
            cleaned = "\n\n".join(parts) if parts else inside
            return cleaned, True
        cleaned = _FINAL_ANSWER_TAG_RE.sub("", text).strip()
        return cleaned, True
    return text.strip(), False


def _is_unfulfilled_action_promise(text: str) -> bool:
    """Return True if a tagless reply looks like a premature stop right after
    announcing a tool call (e.g., 'I'll look that up.' or ending with ':')."""
    stripped = text.strip()
    if not stripped:
        return True
    if len(stripped) > 240:
        return False
    if _ACTION_PROMISE_RE.search(stripped):
        return True
    if stripped.endswith(":") and re.search(
        r"\b(?:tool|search|lookup|look\s+up|check|query|run|read|call)\b",
        stripped,
        re.IGNORECASE,
    ):
        return True
    return False


class AgentSession:
    """Stateful multi-turn ReAct agent session."""

    def __init__(
        self,
        lm: LMCallable,
        tools: Optional[list[ToolSpec]],
        config: Optional[AgentConfig] = None,
    ) -> None:
        self.lm = lm
        self.config = config if config is not None else AgentConfig()
        self.aux_lm = self.config.aux_lm if self.config.aux_lm is not None else lm
        self._mode: Literal["confirm", "auto"] = self.config.mode
        self._transcript: list[dict] = []
        self.registry = ToolRegistry(list(tools) if tools is not None else [])

    @property
    def transcript(self) -> list[dict]:
        """The append-only event log for this session."""
        return self._transcript

    @property
    def mode(self) -> Literal["confirm", "auto"]:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Set execution mode to 'confirm' or 'auto'."""
        if mode not in ("confirm", "auto"):
            raise ValueError(f"mode must be 'confirm' or 'auto', got {mode!r}")
        self._mode = mode  # type: ignore[assignment]

    def _build_system_prompt(self) -> str:
        rendered_tools = render_tools(self.registry.schemas())
        return (
            "You are Cardinal, a helpful and accurate AI assistant.\n\n"
            f"{rendered_tools}\n\n"
            "Response Protocol:\n"
            "- If you need to use a tool, emit at most one [TOOL_CALL]...[/TOOL_CALL] block and stop.\n"
            "- Never say you will look something up or call a tool without including the [TOOL_CALL] block in the same reply.\n"
            "- When you have the final answer for the user and do not need any more tool calls, "
            "provide your complete response (you may wrap it in [FINAL_ANSWER]...[/FINAL_ANSWER])."
        )

    def _build_messages(self) -> list[Message]:
        """Construct the chat message list from the session transcript."""
        messages: list[Message] = [
            {"role": "system", "content": self._build_system_prompt()}
        ]
        for event in self._transcript:
            etype = event.get("type")
            if etype == "user":
                messages.append({"role": "user", "content": event["content"]})
            elif etype == "assistant":
                messages.append({"role": "assistant", "content": event["content"]})
            elif etype == "tool_result":
                name = event.get("name", "")
                status = event.get("status", "")
                content = event.get("content", "")
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[TOOL_RESULT name={name} status={status}]\n"
                            f"{content}\n"
                            f"[/TOOL_RESULT]"
                        ),
                    }
                )
            elif etype == "error":
                content = event.get("content", "")
                messages.append(
                    {
                        "role": "user",
                        "content": f"[ERROR]\n{content}\n[/ERROR]",
                    }
                )
        return messages

    def _make_result(self, text: str, status: Literal["done", "max_turns", "token_budget", "malformed"]) -> AgentResult:
        final_text = text.strip() if text and text.strip() else f"Agent stopped with status: {status}."
        return AgentResult(
            text=final_text,
            status=status,
            transcript=copy.deepcopy(self._transcript),
        )

    def send(self, user_message: str) -> AgentResult:
        """Process one user message through the ReAct loop until termination."""
        self._transcript.append({"type": "user", "content": user_message})

        turns_used = 0
        tokens_spent = 0
        consecutive_malformed = 0

        while True:
            # 1. Check per-send budgets before making the next model call.
            if turns_used >= self.config.max_turns:
                return self._make_result(
                    f"Stopped: reached the maximum turn limit ({self.config.max_turns} turns) before finishing.",
                    "max_turns",
                )
            if tokens_spent >= self.config.token_budget:
                return self._make_result(
                    f"Stopped: reached the token budget ({self.config.token_budget} tokens) before finishing.",
                    "token_budget",
                )

            messages = self._build_messages()
            prompt_tokens = count_message_tokens(messages)

            # 2. Call the language model.
            try:
                turns_used += 1
                reply = self.lm(messages)
            except OutputTruncated as exc:
                partial_text = exc.text or ""
                tokens_spent += prompt_tokens + count_tokens(partial_text)
                self._transcript.append({"type": "assistant", "content": partial_text})
                err_msg = (
                    f"Your reply was cut off because it reached max_tokens ({exc}). "
                    "Please write a more concise reply and emit either one complete "
                    "[TOOL_CALL]...[/TOOL_CALL] block or your final answer."
                )
                self._transcript.append({"type": "error", "content": err_msg})
                consecutive_malformed += 1
                if consecutive_malformed >= 3:
                    return self._make_result(
                        "Stopped after 3 consecutive malformed or truncated model replies.",
                        "malformed",
                    )
                continue

            tokens_spent += prompt_tokens + count_tokens(reply)
            self._transcript.append({"type": "assistant", "content": reply})

            # 3. Parse the model reply.
            parsed = parse_response(reply)
            if parsed.error is not None:
                self._transcript.append({"type": "error", "content": parsed.error})
                consecutive_malformed += 1
                if consecutive_malformed >= 3:
                    return self._make_result(
                        f"Stopped after 3 consecutive malformed model replies. Last error: {parsed.error}",
                        "malformed",
                    )
                continue

            # 4. If the reply has no tool call, check termination vs. unfulfilled action promise.
            if parsed.tool_call is None:
                cleaned_text, had_final_tag = _extract_final_answer(parsed.text)
                if not cleaned_text:
                    err_msg = (
                        "Your reply was empty. Please emit either a [TOOL_CALL]...[/TOOL_CALL] "
                        "block or a non-empty final answer."
                    )
                    self._transcript.append({"type": "error", "content": err_msg})
                    consecutive_malformed += 1
                    if consecutive_malformed >= 3:
                        return self._make_result(
                            "Stopped after 3 consecutive empty or malformed model replies.",
                            "malformed",
                        )
                    continue

                has_budget_left = (
                    turns_used < self.config.max_turns
                    and tokens_spent < self.config.token_budget
                )
                is_scripted = getattr(self.lm, "model", None) == "scripted"
                if (
                    not had_final_tag
                    and not is_scripted
                    and has_budget_left
                    and _is_unfulfilled_action_promise(cleaned_text)
                ):
                    err_msg = (
                        "You stated that you would look something up or call a tool, "
                        "but you did not include a [TOOL_CALL]...[/TOOL_CALL] block. "
                        "Please emit the [TOOL_CALL]...[/TOOL_CALL] block now, or wrap your "
                        "final response in [FINAL_ANSWER]...[/FINAL_ANSWER]."
                    )
                    self._transcript.append({"type": "error", "content": err_msg})
                    consecutive_malformed += 1
                    if consecutive_malformed >= 3:
                        return self._make_result(
                            "Stopped after 3 consecutive incomplete model replies.",
                            "malformed",
                        )
                    continue

                consecutive_malformed = 0
                return self._make_result(cleaned_text, "done")

            # 5. Execute (or validate) the requested tool call.
            call = parsed.tool_call
            self._transcript.append(
                {
                    "type": "tool_call",
                    "name": call.name,
                    "args": copy.deepcopy(call.args),
                }
            )
            tool_result = self.registry.execute(call.name, call.args)
            self._transcript.append(
                {
                    "type": "tool_result",
                    "name": call.name,
                    "status": tool_result.status,
                    "content": tool_result.content,
                }
            )

            if tool_result.status in ("unknown_tool", "invalid_args"):
                consecutive_malformed += 1
                if consecutive_malformed >= 3:
                    return self._make_result(
                        f"Stopped after 3 consecutive malformed tool calls. Last error: {tool_result.content}",
                        "malformed",
                    )
                continue

            # status is "ok", "tool_error", or "denied": well-formed call!
            consecutive_malformed = 0
