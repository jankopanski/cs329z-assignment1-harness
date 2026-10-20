"""Problem 10: Sandboxed terminal tool execution and observation truncation policy."""

from __future__ import annotations

import itertools
import os
from pathlib import Path
from typing import Optional

from cs329z_hw1 import sandbox
from cs329z_hw1.tokens import count_tokens
from cs329z_hw1.types import AgentConfig, ToolResult

MAX_STREAM_TOKENS = 1000
HALF_STREAM_TOKENS = MAX_STREAM_TOKENS // 2
SPILL_DIR = Path("/tmp/cardinal")

_cmd_counter = itertools.count(1)


def _write_spill_file(text: str, cmd_id: int, stream_name: str) -> Optional[Path]:
    """Write full untruncated stream output to /tmp/cardinal/ so the agent can inspect it."""
    for candidate_dir in (
        SPILL_DIR,
        Path(f"/tmp/cardinal_{os.getuid() if hasattr(os, 'getuid') else os.getpid()}"),
    ):
        try:
            candidate_dir.mkdir(parents=True, exist_ok=True)
            path = candidate_dir / f"cmd_{cmd_id:04d}_{stream_name}.log"
            path.write_text(text, encoding="utf-8")
            return path
        except OSError:
            continue
    return None


def _slice_chars_to_token_budget(text: str, max_tokens: int, from_end: bool = False) -> str:
    """Slice ``text`` by character count when a single line exceeds ``max_tokens``."""
    approx_chars = max(64, max_tokens * 3)
    chunk = text[-approx_chars:] if from_end else text[:approx_chars]
    while len(chunk) > 32 and count_tokens(chunk) > max_tokens:
        step = max(16, len(chunk) // 5)
        chunk = chunk[step:] if from_end else chunk[:-step]
    return chunk


def _truncate_stream(text: str, stream_name: str, cmd_id: int) -> str:
    """Return ``text`` in full if <= MAX_STREAM_TOKENS, or Head + Tail + spill-file notice."""
    if not text or count_tokens(text) <= MAX_STREAM_TOKENS:
        return text

    spill_path = _write_spill_file(text, cmd_id, stream_name)
    lines = text.splitlines(keepends=True)
    total_lines = len(lines)
    total_chars = len(text)

    head_lines: list[str] = []
    head_tokens = 0
    for line in lines:
        line_tokens = max(1, count_tokens(line))
        if head_tokens + line_tokens > HALF_STREAM_TOKENS:
            break
        head_lines.append(line)
        head_tokens += line_tokens

    tail_lines_rev: list[str] = []
    tail_tokens = 0
    max_tail_start = len(head_lines)
    for idx in range(len(lines) - 1, max_tail_start - 1, -1):
        line = lines[idx]
        line_tokens = max(1, count_tokens(line))
        if tail_tokens + line_tokens > HALF_STREAM_TOKENS:
            break
        tail_lines_rev.append(line)
        tail_tokens += line_tokens
    tail_lines = list(reversed(tail_lines_rev))

    if head_lines:
        head_str = "".join(head_lines).rstrip("\n")
        head_desc = f"first {len(head_lines)} lines"
    else:
        head_str = _slice_chars_to_token_budget(text, HALF_STREAM_TOKENS, from_end=False)
        head_desc = f"first {len(head_str)} chars"

    if tail_lines:
        tail_str = "".join(tail_lines).rstrip("\n")
        tail_desc = f"last {len(tail_lines)} lines"
    else:
        tail_str = _slice_chars_to_token_budget(text, HALF_STREAM_TOKENS, from_end=True)
        tail_desc = f"last {len(tail_str)} chars"

    spill_hint = (
        f" Full untruncated {stream_name} saved to {spill_path} — "
        f"use sed/head/tail/grep/python3 on {spill_path} to inspect specific lines."
        if spill_path is not None
        else ""
    )
    notice = (
        f"... [TRUNCATED middle of {stream_name}: total {total_lines} lines ({total_chars} chars); "
        f"showing {head_desc} and {tail_desc}.{spill_hint}] ..."
    )
    return f"{head_str}\n{notice}\n{tail_str}"


def execute_terminal_tool(cmd: str, config: AgentConfig) -> ToolResult:
    """Run ``cmd`` in the course sandbox and format its observation as a ``ToolResult``."""
    cmd_id = next(_cmd_counter)
    res = sandbox.run_terminal(
        cmd,
        workspace=config.workspace,
        timeout=config.terminal_timeout,
    )

    if res.rejected:
        return ToolResult(
            status="tool_error",
            content=f"Command rejected by sandbox: {res.reason}",
        )

    stdout_formatted = _truncate_stream(res.stdout, "stdout", cmd_id)
    stderr_formatted = _truncate_stream(res.stderr, "stderr", cmd_id)

    if res.timed_out:
        reason_line = res.reason or f"Command timed out and was killed after {config.terminal_timeout}s."
        return ToolResult(
            status="tool_error",
            content=(
                f"Command timed out (killed after {config.terminal_timeout}s): {reason_line}\n"
                f"exit_code: {res.exit_code}\n"
                f"stdout:\n{stdout_formatted}\n"
                f"stderr:\n{stderr_formatted}"
            ),
        )

    status = "ok" if res.exit_code == 0 else "tool_error"
    content = (
        f"exit_code: {res.exit_code}\n"
        f"stdout:\n{stdout_formatted}\n"
        f"stderr:\n{stderr_formatted}"
    )
    return ToolResult(status=status, content=content)
