"""Problem 12: Persistent cross-session user memory.

Preloaded core memory (system prompt) + BM25 recall + aux_lm conflict resolution (Mem0 pattern).
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Optional

from cs329z_hw1.pipelines.bm25 import build_bm25_index, search_bm25
from cs329z_hw1.types import LMCallable

MEMORY_FILENAME = "memories.json"
RECALL_TOP_K = 5
CANDIDATE_TOP_K = 5

MEMORY_UPDATE_SYSTEM_PROMPT = (
    "You maintain a user's long-term memory store. You are given existing memories (each with an id) "
    "that may relate to a new fact. Decide how to store the new fact and reply with exactly one line:\n"
    "ADD - the new fact is about something the existing memories do not cover.\n"
    "UPDATE <id>: <fact> - the new fact corrects, changes, or refines memory <id>. Write one self-contained "
    "replacement fact that keeps only the current, correct information and drops superseded values.\n"
    "NOOP - the new fact is already fully captured by an existing memory.\n"
    "Preserve exact literals verbatim (numbers, codes, names, dates)."
)

_UPDATE_RE = re.compile(r"^UPDATE\s+\[?(\d+)\]?\s*:\s*(.+)$", re.IGNORECASE)


def _memory_file(memory_dir: Path) -> Path:
    return Path(memory_dir) / MEMORY_FILENAME


def load_memories(memory_dir: Optional[Path]) -> list[dict[str, Any]]:
    """Load the list of stored memory dicts from ``<memory_dir>/memories.json``."""
    if memory_dir is None:
        return []
    path = _memory_file(memory_dir)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [entry for entry in data if isinstance(entry, dict) and isinstance(entry.get("fact"), str)]
    except (OSError, ValueError):
        pass
    return []


def _save_memories(memory_dir: Path, entries: list[dict[str, Any]]) -> None:
    """Persist ``entries`` to ``<memory_dir>/memories.json`` (ids renumbered 1..n)."""
    folder = Path(memory_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for idx, entry in enumerate(entries, start=1):
        entry["id"] = idx
    _memory_file(folder).write_text(
        json.dumps(entries, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _search_facts(entries: list[dict[str, Any]], query: str, k: int) -> list[dict[str, Any]]:
    """Return up to ``k`` stored entries ranked by BM25 against ``query``."""
    if not entries:
        return []
    index = build_bm25_index([entry["fact"] for entry in entries])
    return [entries[doc_idx] for doc_idx, _ in search_bm25(index, query, k=k)]


def _parse_decision(reply: str, candidate_ids: set[int]) -> tuple[str, Optional[int], Optional[str]]:
    """Parse aux_lm's one-line decision into (action, target_id, replacement_fact).

    Anything unparseable falls back to ("add", None, None) so a fact is never lost.
    """
    first_line = next((ln.strip().strip("`*").strip() for ln in reply.splitlines() if ln.strip()), "")
    upper = first_line.upper()
    if upper == "NOOP":
        return "noop", None, None
    m = _UPDATE_RE.match(first_line)
    if m is not None:
        target_id = int(m.group(1))
        replacement = m.group(2).strip()
        if target_id in candidate_ids and replacement:
            return "update", target_id, replacement
    return "add", None, None


def _decide_with_aux_lm(
    candidates: list[dict[str, Any]],
    new_fact: str,
    aux_lm: Optional[LMCallable],
) -> tuple[str, Optional[int], Optional[str]]:
    """Ask aux_lm whether ``new_fact`` should be added, update a candidate, or be skipped."""
    if aux_lm is None:
        return "add", None, None
    existing = "\n".join(f"[{entry['id']}] {entry['fact']}" for entry in candidates)
    try:
        reply = aux_lm(
            [
                {"role": "system", "content": MEMORY_UPDATE_SYSTEM_PROMPT},
                {"role": "user", "content": f"Existing memories:\n{existing}\n\nNew fact: {new_fact}"},
            ]
        )
    except Exception:
        return "add", None, None
    return _parse_decision(reply or "", {entry["id"] for entry in candidates})


def remember_fact(memory_dir: Optional[Path], fact: str, aux_lm: Optional[LMCallable] = None) -> str:
    """Store one fact in ``<memory_dir>/memories.json``, resolving conflicts with related memories via aux_lm."""
    if memory_dir is None:
        raise RuntimeError("Persistent memory is not configured for this session (memory_dir is None).")

    new_fact = " ".join(fact.strip().split())
    if not new_fact:
        return "Ignored empty fact."

    entries = load_memories(memory_dir)
    if any(entry["fact"].strip().lower() == new_fact.lower() for entry in entries):
        return f"Already in memory: {new_fact}"

    candidates = _search_facts(entries, new_fact, CANDIDATE_TOP_K)
    action, target_id, replacement = (
        _decide_with_aux_lm(candidates, new_fact, aux_lm) if candidates else ("add", None, None)
    )

    if action == "noop":
        return f"Already in memory: {new_fact}"
    if action == "update" and target_id is not None and replacement is not None:
        for entry in entries:
            if entry["id"] == target_id:
                entry["fact"] = replacement
                break
        _save_memories(memory_dir, entries)
        return f"Updated memory: {replacement}"

    entries.append({"id": len(entries) + 1, "fact": new_fact})
    _save_memories(memory_dir, entries)
    return f"Stored in memory: {new_fact}"


def recall_facts(memory_dir: Optional[Path], query: str) -> str:
    """Search stored facts in ``<memory_dir>/memories.json`` with BM25."""
    if memory_dir is None:
        return "No memories stored (memory_dir is not configured)."

    entries = load_memories(memory_dir)
    if not entries:
        return "No matching memories found (the memory store is currently empty)."

    hits = _search_facts(entries, query, RECALL_TOP_K)
    if not hits:
        return f"No memories matched query: {query!r}."
    return "Recalled memories:\n" + "\n".join(f"- {entry['fact']}" for entry in hits)


def format_preloaded_memories(memory_dir: Optional[Path], max_facts: int = 20) -> str:
    """Format existing memories from ``memory_dir`` once at session start for the system prompt."""
    entries = load_memories(memory_dir)
    if not entries:
        return ""
    recent = entries[-max_facts:]
    bullets = "\n".join(f"- {e['fact']}" for e in recent)
    return (
        "\n\n## Persistent User Memory (from earlier sessions)\n"
        f"{bullets}\n"
        "Use these stored user facts directly when answering questions in this session "
        "(do not ask the user to repeat information already recorded above)."
    )
