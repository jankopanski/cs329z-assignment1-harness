"""Problem 12: Persistent cross-session user memory.

Preloaded core memory (system prompt) + BM25 recall + aux_lm conflict resolution (Mem0 pattern).
"""

from __future__ import annotations

from dataclasses import dataclass, field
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
    "that may relate to a new fact. Decide how to store the new fact. Reply with one action per line, "
    "using only these actions:\n"
    "ADD - the new fact is about something the existing memories do not cover.\n"
    "UPDATE <id>: <fact> - the new fact corrects, changes, or refines memory <id>. Write one self-contained "
    "replacement fact that keeps only the current, correct information and drops superseded values.\n"
    "DELETE <id> - memory <id> is obsolete or contradicted by the new fact and should be removed "
    "(for example, a duplicate of the memory you UPDATE, or a fact the user retracted).\n"
    "If only part of a memory is obsolete, use UPDATE to keep the still-valid part instead of DELETE.\n"
    "NOOP - the new fact is already fully captured by an existing memory.\n"
    "Valid replies: a single ADD line; a single NOOP line; one UPDATE line plus optional DELETE lines; "
    "or only DELETE lines. Preserve exact literals verbatim (numbers, codes, names, dates)."
)

_ACTION_KEYWORD_RE = re.compile(r"^(ADD|NOOP|UPDATE|DELETE)\b", re.IGNORECASE)
_ADD_RE = re.compile(r"^ADD$", re.IGNORECASE)
_NOOP_RE = re.compile(r"^NOOP$", re.IGNORECASE)
_UPDATE_RE = re.compile(r"^UPDATE\s+\[?(\d+)\]?\s*:\s*(.+)$", re.IGNORECASE)
_DELETE_RE = re.compile(r"^DELETE\s+\[?(\d+)\]?$", re.IGNORECASE)


@dataclass
class MemoryDecision:
    """aux_lm's validated decision for one remember() call."""

    action: str  # "add" | "noop" | "update" | "delete"
    update_id: Optional[int] = None
    update_fact: Optional[str] = None
    delete_ids: list[int] = field(default_factory=list)


_ADD_FALLBACK = MemoryDecision(action="add")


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


def _parse_decision(reply: str, candidate_ids: set[int]) -> MemoryDecision:
    """Parse and validate aux_lm's reply into a MemoryDecision.

    Lines that do not start with an action keyword are ignored. If the action lines break the
    grammar (malformed line, invalid combination, or an id outside ``candidate_ids``), the reply is
    rejected and we fall back to ADD: a fact is never lost and nothing is deleted on ambiguous output.
    """
    adds = noops = 0
    updates: list[tuple[int, str]] = []
    deletes: list[int] = []
    for raw_line in reply.splitlines():
        line = raw_line.strip().strip("`*").strip()
        if not line or _ACTION_KEYWORD_RE.match(line) is None:
            continue
        if _ADD_RE.match(line):
            adds += 1
        elif _NOOP_RE.match(line):
            noops += 1
        elif (m := _UPDATE_RE.match(line)) is not None and m.group(2).strip():
            updates.append((int(m.group(1)), m.group(2).strip()))
        elif (m := _DELETE_RE.match(line)) is not None:
            deletes.append(int(m.group(1)))
        else:
            return _ADD_FALLBACK

    referenced_ids = [uid for uid, _ in updates] + deletes
    if any(ref_id not in candidate_ids for ref_id in referenced_ids):
        return _ADD_FALLBACK

    total = adds + noops + len(updates) + len(deletes)
    if adds == 1 and total == 1:
        return MemoryDecision(action="add")
    if noops == 1 and total == 1:
        return MemoryDecision(action="noop")
    if len(updates) == 1 and adds == 0 and noops == 0:
        update_id, update_fact = updates[0]
        extra_deletes = sorted({d for d in deletes if d != update_id})
        return MemoryDecision(action="update", update_id=update_id, update_fact=update_fact, delete_ids=extra_deletes)
    if deletes and not updates and adds == 0 and noops == 0:
        return MemoryDecision(action="delete", delete_ids=sorted(set(deletes)))
    return _ADD_FALLBACK


def _decide_with_aux_lm(
    candidates: list[dict[str, Any]],
    new_fact: str,
    aux_lm: Optional[LMCallable],
) -> MemoryDecision:
    """Ask aux_lm how ``new_fact`` relates to the candidate memories."""
    if aux_lm is None:
        return _ADD_FALLBACK
    existing = "\n".join(f"[{entry['id']}] {entry['fact']}" for entry in candidates)
    try:
        reply = aux_lm(
            [
                {"role": "system", "content": MEMORY_UPDATE_SYSTEM_PROMPT},
                {"role": "user", "content": f"Existing memories:\n{existing}\n\nNew fact: {new_fact}"},
            ]
        )
    except Exception:
        return _ADD_FALLBACK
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
    decision = _decide_with_aux_lm(candidates, new_fact, aux_lm) if candidates else _ADD_FALLBACK

    if decision.action == "noop":
        return f"Already in memory: {new_fact}"

    if decision.action == "add":
        entries.append({"id": len(entries) + 1, "fact": new_fact})
        _save_memories(memory_dir, entries)
        return f"Stored in memory: {new_fact}"

    # "update" and "delete": hard-delete the listed memories; "update" also rewrites one in place.
    delete_ids = set(decision.delete_ids)
    removed = [entry["fact"] for entry in entries if entry["id"] in delete_ids]
    kept: list[dict[str, Any]] = []
    for entry in entries:
        if entry["id"] in delete_ids:
            continue
        if decision.action == "update" and entry["id"] == decision.update_id:
            entry["fact"] = decision.update_fact
        kept.append(entry)
    _save_memories(memory_dir, kept)

    if decision.action == "delete":
        return "Removed from memory: " + "; ".join(removed)
    result = f"Updated memory: {decision.update_fact}"
    if removed:
        result += "; removed: " + "; ".join(removed)
    return result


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
