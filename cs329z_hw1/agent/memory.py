"""Problem 12: Persistent cross-session user memory (Tiered Core Memory + BM25/Stem Recall + Conflict Resolution)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Optional

from cs329z_hw1.pipelines.bm25 import build_bm25_index, search_bm25, tokenize

MEMORY_FILENAME = "memories.json"

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "does", "for", "from",
    "has", "have", "i", "in", "is", "it", "me", "my", "of", "on", "or",
    "that", "the", "their", "them", "they", "this", "to", "user", "users",
    "was", "what", "when", "where", "which", "who", "whom", "with",
}

# Matches trailing negative/correction clauses such as ", not 30918", " (not 30918)", " instead of 30918".
_NEGATION_CLAUSE_RE = re.compile(
    r"(?:,\s*|\s+\(|\s+)(?:not|instead\s+of|rather\s+than|corrected\s+from|previously)\s+([A-Za-z0-9_-]+)\)?\.?$",
    re.IGNORECASE,
)
_INLINE_NOT_RE = re.compile(
    r"\b(?:not|instead\s+of|rather\s+than|corrected\s+from)\s+([A-Za-z0-9_-]+)\b",
    re.IGNORECASE,
)
_SUBJECT_SPLIT_RE = re.compile(r"\b(?:is|are|was|equals)\b|[:=]", re.IGNORECASE)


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
    """Persist ``entries`` to ``<memory_dir>/memories.json``."""
    folder = Path(memory_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for idx, entry in enumerate(entries, start=1):
        entry["id"] = idx
    _memory_file(folder).write_text(
        json.dumps(entries, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _extract_negated_tokens(fact: str) -> set[str]:
    """Extract explicitly negated tokens (e.g. 'not 30918', 'instead of 30918')."""
    cleaned = " ".join(fact.strip().split())
    negated = {m.lower() for m in _INLINE_NOT_RE.findall(cleaned)}
    m_tail = _NEGATION_CLAUSE_RE.search(cleaned)
    if m_tail is not None:
        negated.add(m_tail.group(1).lower())
    return negated


def _strip_superseded_negation_clause(fact: str, superseded_tokens: set[str]) -> str:
    """Strip a trailing ', not <old>' / '(corrected from <old>)' clause when <old> was in a superseded memory."""
    cleaned = " ".join(fact.strip().split())
    m_tail = _NEGATION_CLAUSE_RE.search(cleaned)
    if m_tail is not None and m_tail.group(1).lower() in superseded_tokens:
        prefix = cleaned[: m_tail.start()].rstrip(" ,;(")
        if prefix:
            return prefix + ("." if fact.strip().endswith(".") and not prefix.endswith(".") else "")
    return cleaned


def _extract_subject_key(fact: str) -> Optional[str]:
    """Extract a normalized attribute subject key before 'is'/':' (e.g. 'employee number', 'cost center')."""
    parts = _SUBJECT_SPLIT_RE.split(fact, maxsplit=1)
    if len(parts) < 2:
        return None
    subj_tokens = [t for t in tokenize(parts[0]) if t not in _STOPWORDS]
    if not subj_tokens or len(subj_tokens) > 5:
        return None
    return " ".join(subj_tokens)


def _should_override_existing(
    existing_fact: str,
    new_fact_cleaned: str,
    negated_tokens: set[str],
) -> bool:
    """Return True if ``new_fact_cleaned`` corrects or supersedes ``existing_fact``."""
    existing_tokens = set(tokenize(existing_fact))
    if negated_tokens and (existing_tokens & negated_tokens):
        return True

    old_subj = _extract_subject_key(existing_fact)
    new_subj = _extract_subject_key(new_fact_cleaned)
    if old_subj is not None and new_subj is not None and old_subj == new_subj:
        return True

    return False


def remember_fact(memory_dir: Optional[Path], fact: str) -> str:
    """Store or update one fact in ``<memory_dir>/memories.json``."""
    if memory_dir is None:
        raise RuntimeError("Persistent memory is not configured for this session (memory_dir is None).")

    normalized_fact = " ".join(fact.strip().split())
    if not normalized_fact:
        return "Ignored empty fact."

    negated_tokens = _extract_negated_tokens(normalized_fact)
    entries = load_memories(memory_dir)
    kept_entries: list[dict[str, Any]] = []
    replaced = False

    for entry in entries:
        old_fact = entry.get("fact", "")
        if old_fact.strip().lower() == normalized_fact.lower():
            return f"Stored in memory: {normalized_fact}"
        if _should_override_existing(old_fact, normalized_fact, negated_tokens):
            if not replaced:
                old_tokens = set(tokenize(old_fact))
                cleaned_replacement = _strip_superseded_negation_clause(normalized_fact, old_tokens)
                kept_entries.append({"id": entry.get("id", 1), "fact": cleaned_replacement})
                normalized_fact = cleaned_replacement
                replaced = True
            continue
        kept_entries.append(entry)

    if not replaced:
        kept_entries.append({"id": len(kept_entries) + 1, "fact": normalized_fact})

    _save_memories(memory_dir, kept_entries)
    return f"Stored in memory: {normalized_fact}"


def _stem_overlap_score(query: str, fact_text: str) -> float:
    """Compute a lightweight morphological/prefix overlap bonus between ``query`` and ``fact_text``."""
    q_tokens = [t for t in tokenize(query) if t not in _STOPWORDS]
    f_tokens = [t for t in tokenize(fact_text) if t not in _STOPWORDS]
    if not q_tokens or not f_tokens:
        return 0.0

    score = 0.0
    for qt in q_tokens:
        for ft in f_tokens:
            if qt == ft:
                score += 1.0
                break
            if len(qt) >= 4 and len(ft) >= 4 and (qt.startswith(ft[:4]) or ft.startswith(qt[:4])):
                score += 0.6
                break
    return score


def recall_facts(memory_dir: Optional[Path], query: str) -> str:
    """Search stored facts in ``<memory_dir>/memories.json`` using BM25 + stem overlap."""
    if memory_dir is None:
        return "No memories stored (memory_dir is not configured)."

    entries = load_memories(memory_dir)
    if not entries:
        return "No matching memories found (the memory store is currently empty)."

    facts = [e["fact"] for e in entries]
    bm25_idx = build_bm25_index(facts)
    bm25_hits = dict(search_bm25(bm25_idx, query, k=len(facts)))

    scored: list[tuple[float, int, str]] = []
    for doc_idx, fact_text in enumerate(facts):
        total_score = bm25_hits.get(doc_idx, 0.0) + _stem_overlap_score(query, fact_text)
        if total_score > 0.0:
            scored.append((total_score, doc_idx, fact_text))

    if scored:
        scored.sort(key=lambda item: (-item[0], item[1]))
        matched_lines = [f"- {text}" for _, _, text in scored]
        return "Recalled memories:\n" + "\n".join(matched_lines)

    # Fallback when the personal store is small (<= 10 facts) and the query is general (e.g. "profile" or "user"):
    if len(facts) <= 10:
        all_lines = [f"- {text}" for text in facts]
        return "No exact keyword match; all stored user memories:\n" + "\n".join(all_lines)

    return f"No memories matched query: {query!r}."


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
