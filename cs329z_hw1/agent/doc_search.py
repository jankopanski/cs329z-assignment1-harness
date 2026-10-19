"""Problem 9 (search_docs): Contextual section-chunked BM25 retrieval and bounded window reading."""

from __future__ import annotations

from dataclasses import dataclass
import re
import threading
from typing import Any, Optional

from cs329z_hw1 import adapters, data
from cs329z_hw1.pipelines.bm25 import BM25Index, build_bm25_index, search_bm25
from cs329z_hw1.tokenizer import tokenize
from cs329z_hw1.tokens import count_tokens
from cs329z_hw1.types import DocWindow, SearchResult

SNIPPET_TARGET_TOKENS = 148  # safely within SNIPPET_MAX_TOKENS = 150
WINDOW_TARGET_TOKENS = 1000  # safely below WINDOW_MAX_TOKENS = 1500 and fits ~5 reads in 6,000-token budget
MAX_CHUNKS_PER_DOC = 2

_DATE_HEADER_RE = re.compile(
    r"^(?:Effective|Posted|Updated|Last updated|Date|As of)\s*:\s*(.+)$",
    re.IGNORECASE,
)


@dataclass
class DocChunk:
    doc_id: str
    title: str
    date_info: str
    heading: str
    start_line: int  # 1-based inclusive
    end_line: int  # 1-based inclusive
    lines: list[str]
    raw_text: str


@dataclass
class DocEntry:
    doc_id: str
    title: str
    date_info: str
    text: str
    lines: list[str]


@dataclass
class DocIndex:
    docs_by_id: dict[str, DocEntry]
    doc_ids: list[str]
    chunks: list[DocChunk]
    chunk_bm25: BM25Index
    doc_bm25: BM25Index
    doc_id_to_idx: dict[str, int]


def _extract_date_info(lines: list[str]) -> str:
    """Extract effective/posted/updated date metadata from the document preamble."""
    dates: list[str] = []
    for line in lines[:12]:
        stripped = line.strip()
        if stripped.startswith("## "):
            break
        m = _DATE_HEADER_RE.match(stripped)
        if m:
            dates.append(stripped)
    return "; ".join(dates)


def _split_doc_into_chunks(entry: DocEntry) -> list[DocChunk]:
    """Split a Markdown document along `## ` section boundaries (with sub-chunking if a section is huge)."""
    lines = entry.lines
    if not lines:
        return [
            DocChunk(
                doc_id=entry.doc_id,
                title=entry.title,
                date_info=entry.date_info,
                heading="",
                start_line=1,
                end_line=1,
                lines=[],
                raw_text="",
            )
        ]

    raw_sections: list[tuple[str, int, int, list[str]]] = []
    cur_lines: list[str] = []
    cur_heading = ""
    cur_start = 1

    for line_no, line in enumerate(lines, start=1):
        if line.startswith("## ") and cur_lines:
            raw_sections.append((cur_heading, cur_start, line_no - 1, cur_lines))
            cur_lines = [line]
            cur_heading = line.strip()
            cur_start = line_no
        else:
            if line.startswith("## "):
                cur_heading = line.strip()
            cur_lines.append(line)

    if cur_lines:
        raw_sections.append((cur_heading, cur_start, len(lines), cur_lines))

    chunks: list[DocChunk] = []
    for heading, s_line, e_line, sec_lines in raw_sections:
        sec_text = "\n".join(sec_lines)
        if count_tokens(sec_text) <= 450 or len(sec_lines) <= 4:
            chunks.append(
                DocChunk(
                    doc_id=entry.doc_id,
                    title=entry.title,
                    date_info=entry.date_info,
                    heading=heading,
                    start_line=s_line,
                    end_line=e_line,
                    lines=sec_lines,
                    raw_text=sec_text,
                )
            )
        else:
            # Sub-chunk unusually long sections into ~350-token windows while preserving line numbers
            sub_start_idx = 0
            while sub_start_idx < len(sec_lines):
                sub_end_idx = sub_start_idx + 1
                while (
                    sub_end_idx < len(sec_lines)
                    and count_tokens("\n".join(sec_lines[sub_start_idx : sub_end_idx + 1])) <= 350
                ):
                    sub_end_idx += 1
                sub_slice = sec_lines[sub_start_idx:sub_end_idx]
                chunks.append(
                    DocChunk(
                        doc_id=entry.doc_id,
                        title=entry.title,
                        date_info=entry.date_info,
                        heading=heading,
                        start_line=s_line + sub_start_idx,
                        end_line=s_line + sub_end_idx - 1,
                        lines=sub_slice,
                        raw_text="\n".join(sub_slice),
                    )
                )
                sub_start_idx = sub_end_idx

    return chunks


def build_doc_index(docs: list[dict]) -> DocIndex:
    """Build a hybrid section-chunk + whole-document BM25 index over ``docs``."""
    docs_by_id: dict[str, DocEntry] = {}
    doc_ids: list[str] = []
    doc_texts: list[str] = []
    doc_id_to_idx: dict[str, int] = {}
    chunks: list[DocChunk] = []

    for d in docs:
        doc_id = d["doc_id"]
        title = d["title"]
        text = d["text"]
        lines = text.splitlines()
        date_info = _extract_date_info(lines)
        entry = DocEntry(
            doc_id=doc_id,
            title=title,
            date_info=date_info,
            text=text,
            lines=lines,
        )
        doc_id_to_idx[doc_id] = len(doc_ids)
        doc_ids.append(doc_id)
        docs_by_id[doc_id] = entry
        doc_texts.append(text)
        chunks.extend(_split_doc_into_chunks(entry))

    chunk_bm25 = build_bm25_index([c.raw_text for c in chunks])
    doc_bm25 = build_bm25_index(doc_texts)
    return DocIndex(
        docs_by_id=docs_by_id,
        doc_ids=doc_ids,
        chunks=chunks,
        chunk_bm25=chunk_bm25,
        doc_bm25=doc_bm25,
        doc_id_to_idx=doc_id_to_idx,
    )


def _extract_snippet_from_chunk(
    chunk: DocChunk,
    query_terms: set[str],
    idf_map: dict[str, float],
) -> tuple[str, int, int]:
    """Extract a snippet <= SNIPPET_TARGET_TOKENS from ``chunk`` that includes
    the best-matching line(s) and shares >= 4 consecutive tokens with the doc."""
    sec_lines = chunk.lines
    if not sec_lines:
        return "", chunk.start_line, chunk.end_line

    full_text = chunk.raw_text
    if count_tokens(full_text) <= SNIPPET_TARGET_TOKENS and full_text.strip():
        return full_text, chunk.start_line, chunk.end_line

    # Score each line in the chunk by IDF-weighted distinct query term overlap
    best_idx = 0
    best_score = -1.0
    for idx, line in enumerate(sec_lines):
        line_tokens = set(tokenize(line))
        overlap = line_tokens & query_terms
        score = sum(idf_map.get(t, 1.0) for t in overlap)
        # Prefer non-empty lines with higher overlap, breaking ties by earlier line
        if score > best_score or (score == best_score and best_score == 0 and line.strip() and not sec_lines[best_idx].strip()):
            best_score = score
            best_idx = idx

    best_line = sec_lines[best_idx]
    # Defensive check if a single line ever exceeds SNIPPET_TARGET_TOKENS
    if count_tokens(best_line) > SNIPPET_TARGET_TOKENS:
        words = best_line.split()
        # Find the first word containing a query token
        match_word_idx = 0
        for w_idx, w in enumerate(words):
            if set(tokenize(w)) & query_terms:
                match_word_idx = w_idx
                break
        lo_w = max(0, match_word_idx - 10)
        hi_w = min(len(words), lo_w + 20)
        while hi_w < len(words) and count_tokens(" ".join(words[lo_w : hi_w + 1])) <= SNIPPET_TARGET_TOKENS:
            hi_w += 1
        while lo_w > 0 and count_tokens(" ".join(words[lo_w - 1 : hi_w])) <= SNIPPET_TARGET_TOKENS:
            lo_w -= 1
        return " ".join(words[lo_w:hi_w]), chunk.start_line + best_idx, chunk.start_line + best_idx

    lo = best_idx
    hi = best_idx
    # Try to include the section heading at index 0 if it fits alongside best_line
    include_heading = False
    if best_idx > 0 and sec_lines[0].startswith("## "):
        candidate = sec_lines[0] + "\n" + best_line
        if count_tokens(candidate) <= SNIPPET_TARGET_TOKENS:
            include_heading = True

    def _assemble(lo_i: int, hi_i: int) -> str:
        body = "\n".join(sec_lines[lo_i : hi_i + 1])
        if include_heading and lo_i > 0:
            return sec_lines[0] + "\n" + body
        return body

    # Expand forward and backward within the chunk while staying <= SNIPPET_TARGET_TOKENS
    changed = True
    while changed:
        changed = False
        if hi + 1 < len(sec_lines):
            cand = _assemble(lo, hi + 1)
            if count_tokens(cand) <= SNIPPET_TARGET_TOKENS:
                hi += 1
                changed = True
        if lo - 1 >= 0:
            cand = _assemble(lo - 1, hi)
            if count_tokens(cand) <= SNIPPET_TARGET_TOKENS:
                lo -= 1
                changed = True

    snippet = _assemble(lo, hi)
    actual_start = chunk.start_line if (include_heading and lo > 0) else (chunk.start_line + lo)
    actual_end = chunk.start_line + hi
    return snippet, actual_start, actual_end


def search_docs_index(index: DocIndex, query: str, k: int = 5) -> list[SearchResult]:
    """Search ``index`` for ``query`` and return at most ``k`` SearchResult dicts."""
    if k <= 0:
        return []
    query_terms = set(tokenize(query))
    if not query_terms:
        return []

    chunk_hits = search_bm25(index.chunk_bm25, query, k=len(index.chunks))
    if not chunk_hits:
        return []

    doc_hits = dict(search_bm25(index.doc_bm25, query, k=len(index.doc_ids)))

    # Combine section-chunk BM25 score with a modest whole-document BM25 bonus
    # so sections inside documents whose title/body also match other query words rank higher.
    scored_chunks: list[tuple[float, int]] = []
    for chunk_idx, c_score in chunk_hits:
        chunk = index.chunks[chunk_idx]
        d_idx = index.doc_id_to_idx[chunk.doc_id]
        d_score = doc_hits.get(d_idx, 0.0)
        combined = c_score + 0.25 * d_score
        scored_chunks.append((combined, chunk_idx))

    scored_chunks.sort(key=lambda pair: (-pair[0], pair[1]))

    idf_map = getattr(index.chunk_bm25, "idf", {})
    results: list[SearchResult] = []
    per_doc_counts: dict[str, int] = {}
    deferred: list[int] = []

    for _, chunk_idx in scored_chunks:
        chunk = index.chunks[chunk_idx]
        cnt = per_doc_counts.get(chunk.doc_id, 0)
        if cnt >= MAX_CHUNKS_PER_DOC:
            deferred.append(chunk_idx)
            continue
        per_doc_counts[chunk.doc_id] = cnt + 1
        snippet, s_line, e_line = _extract_snippet_from_chunk(chunk, query_terms, idf_map)
        doc_entry = index.docs_by_id[chunk.doc_id]
        res: dict[str, Any] = {
            "doc_id": chunk.doc_id,
            "title": chunk.title,
            "snippet": snippet,
            "start_line": s_line,
            "end_line": e_line,
            "section_start_line": chunk.start_line,
            "section_end_line": chunk.end_line,
            "total_lines": len(doc_entry.lines),
            "date": chunk.date_info,
        }
        results.append(res)  # type: ignore[arg-type]
        if len(results) >= k:
            break

    # If fewer than k results were found due to the per-doc cap, fill from deferred matching chunks
    if len(results) < k and deferred:
        for chunk_idx in deferred:
            chunk = index.chunks[chunk_idx]
            snippet, s_line, e_line = _extract_snippet_from_chunk(chunk, query_terms, idf_map)
            doc_entry = index.docs_by_id[chunk.doc_id]
            res = {
                "doc_id": chunk.doc_id,
                "title": chunk.title,
                "snippet": snippet,
                "start_line": s_line,
                "end_line": e_line,
                "section_start_line": chunk.start_line,
                "section_end_line": chunk.end_line,
                "total_lines": len(doc_entry.lines),
                "date": chunk.date_info,
            }
            results.append(res)  # type: ignore[arg-type]
            if len(results) >= k:
                break

    return results


def read_doc_window(index: DocIndex, doc_id: str, start_line: int = 1) -> DocWindow:
    """Read a bounded window (<= WINDOW_TARGET_TOKENS tokens) of ``doc_id`` starting at ``start_line``."""
    if not isinstance(doc_id, str) or doc_id not in index.docs_by_id:
        raise LookupError(f"Unknown doc_id {doc_id!r}. Available documents: {', '.join(index.doc_ids)}")
    if isinstance(start_line, bool) or not isinstance(start_line, int):
        raise ValueError(f"start_line must be an integer, got {start_line!r}")

    entry = index.docs_by_id[doc_id]
    lines = entry.lines
    total_lines = len(lines)

    if start_line < 1 or start_line > total_lines:
        raise ValueError(
            f"start_line {start_line} is outside valid range 1..{total_lines} for document {doc_id!r}"
        )

    start_idx = start_line - 1
    end_idx = start_idx + 1

    while end_idx < total_lines:
        candidate = "\n".join(lines[start_idx : end_idx + 1])
        if count_tokens(candidate) > WINDOW_TARGET_TOKENS:
            break
        end_idx += 1

    window_text = "\n".join(lines[start_idx:end_idx])
    return {
        "doc_id": doc_id,
        "start_line": start_line,
        "end_line": end_idx,
        "total_lines": total_lines,
        "text": window_text,
    }


_doc_store_lock = threading.Lock()
_cached_doc_index: Optional[DocIndex] = None


def get_shared_doc_index() -> DocIndex:
    """Lazily build and cache the shared DocIndex over data.load_docs()."""
    global _cached_doc_index
    with _doc_store_lock:
        if _cached_doc_index is None:
            _cached_doc_index = build_doc_index(data.load_docs())
        return _cached_doc_index


def format_search_docs_output(query: str, k: int = 5, index: Optional[Any] = None) -> str:
    """Execute ``search_docs`` and format the results (or empty-result guidance) for the LLM."""
    idx = index if index is not None else get_shared_doc_index()
    results = adapters.run_search_docs(idx, query, k=k)
    if not results:
        available_ids = ", ".join(getattr(idx, "doc_ids", []))
        id_hint = (
            f"\nAvailable document IDs (which can also be read directly with read_doc): {available_ids}"
            if available_ids
            else ""
        )
        return (
            f"No Cardinal Energy documents matched query {query!r}. "
            "Because search_docs uses exact BM25 word matching, try searching again with "
            "alternative keywords, synonyms, or broader policy terms."
            f"{id_hint}"
        )

    header = (
        "Note: search_docs returns ONLY a short excerpt (lines start_line..end_line of total_lines), "
        "NOT the full section or document.\n"
        "- If a matching document or newer announcement/memo does not show the complete answer in the "
        "short snippet below, you MUST call read_doc(doc_id=..., start_line=...) (use start_line=1 for "
        "short announcements/memos, or the snippet's start_line for longer documents) to read the full section.\n"
        "- When two documents, memos, or announcements cover the same topic and disagree, the one with "
        "the later effective/posted date supersedes the earlier one."
    )
    blocks: list[str] = [header]
    for rank, item in enumerate(results, start=1):
        date_part = f" | {item['date']}" if item.get("date") else ""
        loc_part = ""
        trunc_note = ""
        if "start_line" in item and "end_line" in item:
            s_line = item["start_line"]
            e_line = item["end_line"]
            sec_s = item.get("section_start_line", s_line)
            sec_e = item.get("section_end_line", e_line)
            total_part = f" of {item['total_lines']}" if "total_lines" in item else ""
            loc_part = f" | lines {s_line}..{e_line}{total_part}"
            if s_line > sec_s or e_line < sec_e:
                trunc_note = (
                    f"\n[Section truncated: snippet shows only lines {s_line}..{e_line} of section "
                    f"lines {sec_s}..{sec_e}. Call read_doc(doc_id={item['doc_id']!r}, start_line={sec_s}) "
                    f"to read the full section.]"
                )
        blocks.append(
            f"[{rank}] doc_id={item['doc_id']} | title={item['title']}{date_part}{loc_part}\n"
            f"Snippet:\n{item['snippet']}{trunc_note}"
        )
    return "\n\n".join(blocks)


def format_read_doc_output(doc_id: str, start_line: int = 1, index: Optional[Any] = None) -> str:
    """Execute ``read_doc`` and format the bounded line window and metadata for the LLM."""
    idx = index if index is not None else get_shared_doc_index()
    win = adapters.run_read_doc(idx, doc_id, start_line=start_line)
    meta_parts = [f"Document: {win['doc_id']}"]
    docs_map = getattr(idx, "docs_by_id", None)
    if isinstance(docs_map, dict) and win["doc_id"] in docs_map:
        entry = docs_map[win["doc_id"]]
        if getattr(entry, "title", ""):
            meta_parts.append(f"Title: {entry.title}")
        if getattr(entry, "date_info", ""):
            meta_parts.append(entry.date_info)
    meta_parts.append(f"Lines: {win['start_line']}..{win['end_line']} of {win['total_lines']}")
    header = " | ".join(meta_parts)
    footer = ""
    if win["end_line"] < win["total_lines"]:
        footer = (
            f"\n[... To read the next window, call read_doc(doc_id={win['doc_id']!r}, "
            f"start_line={win['end_line'] + 1})]"
        )
    return f"{header}\n{win['text']}{footer}"
