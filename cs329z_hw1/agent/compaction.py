"""Problem 11: Two-stage context compaction (Observation Masking to /tmp/cardinal + Claude Code 5-section summary)."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Optional

from cs329z_hw1.tokens import count_message_tokens, count_tokens
from cs329z_hw1.types import AgentConfig, LMCallable, Message

OBS_SPILL_DIR = Path("/tmp/cardinal")

_TOOL_CALL_BLOCK_RE = re.compile(r"\[TOOL_CALL\]\s*(.*?)\s*\[/TOOL_CALL\]", re.DOTALL)
_FINAL_ANSWER_TAG_RE = re.compile(r"\[/?FINAL_ANSWER\]")

COMPACTION_SYSTEM_PROMPT = (
    "You are the context compaction assistant for an AI agent harness. "
    "Given an optional Prior Summary, the newly compacted conversation turns, and the active user request, "
    "produce an updated state summary in under 250 words using ONLY the four Markdown headings below:\n\n"
    "### Primary Request\n"
    "- The user's overarching goal as it has evolved across the session.\n\n"
    "### Explicit User Constraints\n"
    "- Every explicit rule, preference, budget, number, date, location, or negative constraint ('not X') "
    "stated by the user. Carry forward all constraints from the Prior Summary unless a later user message "
    "explicitly overrides them.\n\n"
    "### Key Findings & Actions Taken\n"
    "- Key facts discovered, completed checks/actions, and any /tmp/cardinal/ observation log paths. "
    "Merge important findings from the Prior Summary with the new turns.\n\n"
    "### Current Pending Task\n"
    "- The immediate request or sub-task currently being worked on.\n\n"
    "Preserve exact literals verbatim (numbers, dollar amounts, names, locations, IDs, reference codes, "
    "and file paths). Output only the four sections with no preamble."
)


@dataclass
class CompactionState:
    """Per-session cache for spilled observations and amortized compaction summaries."""

    spill_paths: dict[int, Path] = field(default_factory=dict)
    masked_replacements: dict[int, str] = field(default_factory=dict)
    compacted_upto_seg: int = 0
    cached_aux_summary: str = ""


def _write_observation_spill(content: str, tool_name: str) -> Optional[Path]:
    """Write a full tool observation to /tmp/cardinal/obs_<content hash>_<tool>.log.

    Naming by content hash keeps the path stable across runs (cache-friendly) and unique per content
    (concurrent conversations never overwrite each other's files)."""
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", tool_name or "tool")
    for candidate_dir in (
        OBS_SPILL_DIR,
        Path(f"/tmp/cardinal_{os.getuid() if hasattr(os, 'getuid') else os.getpid()}"),
    ):
        try:
            candidate_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
            path = candidate_dir / f"obs_{digest}_{safe_name}.log"
            if not path.exists():  # same name means same content, so an existing file is already correct
                path.write_text(content, encoding="utf-8")
            return path
        except OSError:
            continue
    return None


def _ensure_spill_path(
    transcript: list[dict[str, Any]],
    event_idx: int,
    state: CompactionState,
) -> Optional[Path]:
    """Ensure the tool_result at ``event_idx`` is written to /tmp/cardinal/ and return its Path."""
    if event_idx not in state.spill_paths:
        ev = transcript[event_idx]
        name = ev.get("name", "tool")
        raw_content = ev.get("content", "") or ""
        spill_path = _write_observation_spill(raw_content, name)
        if spill_path is not None:
            state.spill_paths[event_idx] = spill_path
    return state.spill_paths.get(event_idx)


def _format_call_signature(name: str, args: Optional[dict[str, Any]]) -> str:
    """Format a compact one-line tool(arg=val) signature."""
    if not args:
        return f"{name}()"
    parts: list[str] = []
    for k, v in args.items():
        val_str = json.dumps(v, ensure_ascii=False)
        if len(val_str) > 48:
            val_str = val_str[:45] + "..."
        parts.append(f"{k}={val_str}")
    joined = ", ".join(parts)
    if len(joined) > 80:
        joined = joined[:77] + "..."
    return f"{name}({joined})"


def _deduce_followup_summary(
    transcript: list[dict[str, Any]],
    result_event_idx: int,
    raw_content: str,
) -> str:
    """Deduce a 1-line summary of the observation from the follow-up assistant reply in the transcript."""
    for idx in range(result_event_idx + 1, min(len(transcript), result_event_idx + 4)):
        ev = transcript[idx]
        etype = ev.get("type")
        if etype == "user":
            break
        if etype == "assistant":
            reply = ev.get("content", "") or ""
            without_tool = _TOOL_CALL_BLOCK_RE.sub("", reply)
            cleaned = _FINAL_ANSWER_TAG_RE.sub("", without_tool).strip()
            if cleaned:
                one_line = " ".join(cleaned.split())
                return one_line[:140] + ("..." if len(one_line) > 140 else "")
            m = _TOOL_CALL_BLOCK_RE.search(reply)
            if m is not None:
                try:
                    payload = json.loads(m.group(1))
                    next_name = payload.get("name", "tool")
                    next_args = payload.get("args", {})
                    return f"Proceeded to {_format_call_signature(next_name, next_args)}"
                except Exception:
                    pass
    first_non_empty = next((ln.strip() for ln in raw_content.splitlines() if ln.strip()), "")
    if len(first_non_empty) > 100:
        first_non_empty = first_non_empty[:97] + "..."
    return first_non_empty or "empty output"


def _build_masked_observation_text(
    transcript: list[dict[str, Any]],
    event_idx: int,
    state: CompactionState,
) -> str:
    """Return the 1-line masked replacement with follow-up deduction and /tmp/cardinal pointer."""
    if event_idx in state.masked_replacements:
        return state.masked_replacements[event_idx]

    ev = transcript[event_idx]
    name = ev.get("name", "tool")
    status = ev.get("status", "ok")
    raw_content = ev.get("content", "") or ""

    call_args: Optional[dict[str, Any]] = None
    if event_idx > 0 and transcript[event_idx - 1].get("type") == "tool_call":
        call_args = transcript[event_idx - 1].get("args")

    spill_path = _ensure_spill_path(transcript, event_idx, state)
    call_sig = _format_call_signature(name, call_args)
    followup = _deduce_followup_summary(transcript, event_idx, raw_content)
    path_note = f"Full output in {spill_path}" if spill_path is not None else "Full output omitted"

    masked_text = (
        f"[Archived output of {call_sig} (status={status}) | "
        f'Follow-up: "{followup}" | {path_note}]'
    )
    state.masked_replacements[event_idx] = masked_text
    return masked_text


def _truncate_text_to_tokens(
    text: str,
    max_tokens: int,
    spill_path: Optional[Path] = None,
) -> str:
    """Truncate ``text`` (Head + Tail) so its token count is at most ``max_tokens``."""
    if max_tokens <= 0:
        return ""
    if count_tokens(text) <= max_tokens:
        return text

    pointer = f" (Full output in {spill_path})" if spill_path is not None else ""
    banner = f"\n... [truncated to fit context_budget{pointer}] ...\n"
    banner_tokens = count_tokens(banner)
    avail = max(16, max_tokens - banner_tokens)
    half_tokens = max(8, avail // 2)

    approx_chars = max(32, half_tokens * 3)
    head = text[:approx_chars]
    while len(head) > 16 and count_tokens(head) > half_tokens:
        head = head[: max(16, int(len(head) * 0.75))]

    tail = text[-approx_chars:]
    while len(tail) > 16 and count_tokens(tail) > half_tokens:
        tail = tail[-max(16, int(len(tail) * 0.75)) :]

    combined = f"{head}{banner}{tail}"
    while len(combined) > 32 and count_tokens(combined) > max_tokens:
        shrink = max(16, int(len(head) * 0.7))
        head = head[:shrink]
        tail = tail[-shrink:]
        combined = f"{head}{banner}{tail}"
    return combined


def _event_to_message(
    transcript: list[dict[str, Any]],
    event_idx: int,
    masked_indices: set[int],
    state: CompactionState,
) -> Optional[Message]:
    """Convert one transcript event into a chat Message (applying observation masking if in masked_indices)."""
    ev = transcript[event_idx]
    etype = ev.get("type")
    if etype == "user":
        return {"role": "user", "content": ev.get("content", "")}
    if etype == "assistant":
        return {"role": "assistant", "content": ev.get("content", "")}
    if etype == "tool_result":
        name = ev.get("name", "")
        status = ev.get("status", "")
        if event_idx in masked_indices:
            body = _build_masked_observation_text(transcript, event_idx, state)
        else:
            body = ev.get("content", "")
        return {
            "role": "user",
            "content": f"[TOOL_RESULT name={name} status={status}]\n{body}\n[/TOOL_RESULT]",
        }
    if etype == "error":
        return {
            "role": "user",
            "content": f"[ERROR]\n{ev.get('content', '')}\n[/ERROR]",
        }
    return None


def _segment_event_indices(transcript: list[dict[str, Any]]) -> list[list[int]]:
    """Partition transcript event indices into segments, each starting at a 'user' event."""
    segments: list[list[int]] = []
    current: list[int] = []
    for idx, ev in enumerate(transcript):
        if ev.get("type") == "user" and current:
            segments.append(current)
            current = [idx]
        else:
            current.append(idx)
    if current:
        segments.append(current)
    return segments


def _fit_messages_by_truncating_large_results(
    messages: list[Message],
    transcript: list[dict[str, Any]],
    msg_to_event_idx: dict[int, int],
    budget: int,
    state: CompactionState,
) -> list[Message]:
    """Ensure ``count_message_tokens(messages) <= budget`` even when a single tool output is huge."""
    if count_message_tokens(messages) <= budget:
        return messages

    result_msg_positions = [
        pos
        for pos, ev_idx in msg_to_event_idx.items()
        if transcript[ev_idx].get("type") == "tool_result"
    ]

    # First, mask all earlier tool_results before the very last tool_result in the list.
    for pos in result_msg_positions[:-1]:
        if count_message_tokens(messages) <= budget:
            return messages
        ev_idx = msg_to_event_idx[pos]
        ev = transcript[ev_idx]
        masked_body = _build_masked_observation_text(transcript, ev_idx, state)
        messages[pos] = {
            "role": "user",
            "content": f"[TOOL_RESULT name={ev.get('name', '')} status={ev.get('status', '')}]\n{masked_body}\n[/TOOL_RESULT]",
        }

    if count_message_tokens(messages) <= budget:
        return messages

    # Next, truncate any remaining oversized tool_result(s) (Head + Tail + /tmp/cardinal pointer).
    for pos in reversed(result_msg_positions):
        overage = count_message_tokens(messages) - budget
        if overage <= 0:
            break
        ev_idx = msg_to_event_idx[pos]
        ev = transcript[ev_idx]
        name = ev.get("name", "tool")
        status = ev.get("status", "ok")
        raw_content = ev.get("content", "") or ""
        spill_path = _ensure_spill_path(transcript, ev_idx, state)

        current_msg_tokens = count_tokens(messages[pos]["content"])
        target_body_tokens = max(40, current_msg_tokens - overage - 35)
        truncated_body = _truncate_text_to_tokens(raw_content, target_body_tokens, spill_path)
        messages[pos] = {
            "role": "user",
            "content": f"[TOOL_RESULT name={name} status={status}]\n{truncated_body}\n[/TOOL_RESULT]",
        }

    # Final safety guard: if a [COMPACTED_SUMMARY] message is present at messages[1] and we are still
    # slightly over budget due to a long active turn, trim the summary to fit.
    overage = count_message_tokens(messages) - budget
    if overage > 0 and len(messages) > 1 and messages[1]["content"].startswith("[COMPACTED_SUMMARY]"):
        cur_summary_tokens = count_tokens(messages[1]["content"])
        target_summary_tokens = max(80, cur_summary_tokens - overage - 15)
        messages[1] = {
            "role": "user",
            "content": _truncate_text_to_tokens(messages[1]["content"], target_summary_tokens),
        }

    return messages


def _summarize_with_aux_lm(
    transcript: list[dict[str, Any]],
    compacted_segments: list[list[int]],
    active_user_content: str,
    aux_lm: Optional[LMCallable],
    state: CompactionState,
) -> str:
    """Call ``aux_lm`` (cached by compacted segment count) to generate the 4 structured compaction sections."""
    num_segs = len(compacted_segments)
    if num_segs == 0:
        return ""
    if state.compacted_upto_seg == num_segs and state.cached_aux_summary:
        return state.cached_aux_summary
    if aux_lm is None:
        return ""

    digest_lines: list[str] = []
    if state.cached_aux_summary:
        digest_lines.append(f"[Prior Summary]\n{state.cached_aux_summary}\n")

    start_seg = state.compacted_upto_seg if state.cached_aux_summary else 0
    digest_lines.append("[Newly Compacted Turns]")
    for seg_i in range(start_seg, num_segs):
        seg = compacted_segments[seg_i]
        for ev_idx in seg:
            ev = transcript[ev_idx]
            etype = ev.get("type")
            if etype == "user":
                digest_lines.append(f"User (Turn {seg_i + 1}): {ev.get('content', '')}")
            elif etype == "tool_result":
                masked = _build_masked_observation_text(transcript, ev_idx, state)
                digest_lines.append(f"Tool Result (Turn {seg_i + 1}): {masked}")
            elif etype == "assistant":
                cleaned = _FINAL_ANSWER_TAG_RE.sub(
                    "", _TOOL_CALL_BLOCK_RE.sub("", ev.get("content", "") or "")
                ).strip()
                if cleaned:
                    digest_lines.append(f"Assistant (Turn {seg_i + 1}): {cleaned[:200]}")

    digest_lines.append(f"\n[Active User Request]\n{active_user_content}")
    prompt_body = "\n".join(digest_lines)
    if count_tokens(prompt_body) > 2200:
        prompt_body = _truncate_text_to_tokens(prompt_body, 2200)

    try:
        summary_reply = aux_lm(
            [
                {"role": "system", "content": COMPACTION_SYSTEM_PROMPT},
                {"role": "user", "content": prompt_body},
            ]
        )
        summary_clean = (summary_reply or "").strip()
    except Exception:
        summary_clean = state.cached_aux_summary

    state.compacted_upto_seg = num_segs
    state.cached_aux_summary = summary_clean
    return summary_clean


def _build_compacted_summary_message(
    transcript: list[dict[str, Any]],
    compacted_segments: list[list[int]],
    active_user_content: str,
    aux_lm: Optional[LMCallable],
    state: CompactionState,
    max_summary_tokens: int,
) -> Message:
    """Build the 5-section [COMPACTED_SUMMARY] message (All User Messages + 4 aux_lm sections)."""
    aux_summary = _summarize_with_aux_lm(
        transcript, compacted_segments, active_user_content, aux_lm, state
    )

    user_lines: list[str] = []
    for seg_i, seg in enumerate(compacted_segments):
        for ev_idx in seg:
            ev = transcript[ev_idx]
            if ev.get("type") == "user":
                seg_user = " ".join((ev.get("content", "") or "").split())
                if seg_user:
                    user_lines.append(f"- Turn {seg_i + 1}: {seg_user}")
            elif ev.get("type") == "tool_result":
                _ensure_spill_path(transcript, ev_idx, state)

    all_users_text = "\n".join(user_lines)
    if count_tokens(all_users_text) > max(120, max_summary_tokens // 3) and len(user_lines) > 4:
        kept_users = [user_lines[0], "- ... (middle requests compacted) ..."] + user_lines[-3:]
        all_users_text = "\n".join(kept_users)

    # When aux_lm is a mock (like canned_aux in unit tests) that does not emit the 4 headings,
    # format the 4 headings cleanly around its reply.
    if "### Primary Request" in aux_summary:
        llm_sections = aux_summary
    else:
        first_user = user_lines[0] if user_lines else "- None."
        active_preview = " ".join(active_user_content.split())[:200]
        llm_sections = (
            "### Primary Request\n"
            f"{first_user}\n\n"
            "### Explicit User Constraints\n"
            f"{first_user}\n\n"
            "### Key Findings & Actions Taken\n"
            f"- {aux_summary or 'Earlier turns completed and archived in /tmp/cardinal/.'}\n\n"
            "### Current Pending Task\n"
            f"- {active_preview}"
        )

    content = (
        "[COMPACTED_SUMMARY]\n"
        "### All User Messages\n"
        f"{all_users_text}\n\n"
        f"{llm_sections}\n"
        "[/COMPACTED_SUMMARY]"
    )

    if count_tokens(content) > max_summary_tokens:
        content = _truncate_text_to_tokens(content, max_summary_tokens)

    return {"role": "user", "content": content}


def _project_tail_messages(
    sys_msg: Message,
    summary_msg: Optional[Message],
    segments: list[list[int]],
    start_seg: int,
    transcript: list[dict[str, Any]],
    masked_indices: set[int],
    state: CompactionState,
) -> tuple[list[Message], dict[int, int]]:
    """Build [sys_msg, (optional summary_msg), *events from segments[start_seg:]]."""
    msgs: list[Message] = [sys_msg]
    if summary_msg is not None:
        msgs.append(summary_msg)
    msg_map: dict[int, int] = {}
    for seg in segments[start_seg:]:
        for ev_idx in seg:
            m = _event_to_message(transcript, ev_idx, masked_indices, state)
            if m is not None:
                msg_map[len(msgs)] = ev_idx
                msgs.append(m)
    return msgs, msg_map


def build_compacted_messages(
    system_prompt: str,
    transcript: list[dict[str, Any]],
    config: AgentConfig,
    aux_lm: Optional[LMCallable],
    state: CompactionState,
) -> list[Message]:
    """Project ``transcript`` into ``messages`` guaranteed to satisfy ``count_message_tokens(messages) <= config.context_budget``."""
    budget = config.context_budget
    sys_msg: Message = {"role": "system", "content": system_prompt}
    segments = _segment_event_indices(transcript)
    if not segments:
        return [sys_msg]

    active_seg = segments[-1]
    active_user_content = transcript[active_seg[0]].get("content", "") if active_seg else ""
    sys_tokens = count_message_tokens([sys_msg])
    max_summary_tokens = max(180, min(900, (budget - sys_tokens) // 3))

    # Build the existing [COMPACTED_SUMMARY] if earlier turns were already compacted in this session.
    start_seg = min(state.compacted_upto_seg, len(segments) - 1)
    summary_msg: Optional[Message] = None
    if start_seg > 0:
        summary_msg = _build_compacted_summary_message(
            transcript=transcript,
            compacted_segments=segments[:start_seg],
            active_user_content=active_user_content,
            aux_lm=aux_lm,
            state=state,
            max_summary_tokens=max_summary_tokens,
        )

    # 1. Check if the current unmasked tail (segments[start_seg:]) fits within budget.
    base_msgs, base_map = _project_tail_messages(
        sys_msg, summary_msg, segments, start_seg, transcript, set(), state
    )
    if count_message_tokens(base_msgs) <= budget:
        return base_msgs

    # 2. Stage 1 — Observation Masking (microcompact) over completed turns in segments[start_seg:-1].
    masked_indices: set[int] = set()
    for seg in segments[start_seg:-1]:
        for ev_idx in seg:
            if transcript[ev_idx].get("type") == "tool_result":
                masked_indices.add(ev_idx)
                cand_msgs, _ = _project_tail_messages(
                    sys_msg, summary_msg, segments, start_seg, transcript, masked_indices, state
                )
                if count_message_tokens(cand_msgs) <= budget:
                    return cand_msgs

    # 3. Stage 2 — Advance [COMPACTED_SUMMARY] via aux_lm to cover all completed turns segments[:-1].
    if len(segments) > 1:
        summary_msg = _build_compacted_summary_message(
            transcript=transcript,
            compacted_segments=segments[:-1],
            active_user_content=active_user_content,
            aux_lm=aux_lm,
            state=state,
            max_summary_tokens=max_summary_tokens,
        )
        stage2_msgs, stage2_map = _project_tail_messages(
            sys_msg, summary_msg, segments, len(segments) - 1, transcript, set(), state
        )
        if count_message_tokens(stage2_msgs) <= budget:
            return stage2_msgs
        return _fit_messages_by_truncating_large_results(
            stage2_msgs, transcript, stage2_map, budget, state
        )

    # 4. Single-request session whose own tool outputs exceed budget: truncate oversized tool outputs.
    return _fit_messages_by_truncating_large_results(
        base_msgs, transcript, base_map, budget, state
    )
