"""Problem 8: Assembly and implementation of the 10 Cardinal tools."""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from cs329z_hw1 import adapters, data, sandbox
from cs329z_hw1.agent.doc_search import get_shared_doc_index
from cs329z_hw1.cardinal import CARDINAL_TOOLS, cardinal_spec
from cs329z_hw1.pipelines.bm25 import BM25Index, build_bm25_index, search_bm25
from cs329z_hw1.pipelines.digest import generate_daily_digest
from cs329z_hw1.pipelines.email_qa import answer_email_qa
from cs329z_hw1.types import AgentConfig, Email, LMCallable, ToolSpec

_email_store_lock = threading.Lock()
_cached_emails_id: Optional[int] = None
_cached_emails_list: Optional[list[Email]] = None
_cached_emails_by_id: Optional[dict[str, Email]] = None
_cached_email_bm25: Optional[BM25Index] = None


def _get_email_store() -> tuple[list[Email], dict[str, Email], BM25Index]:
    """Lazily load the email archive and build its BM25 index on first tool use."""
    global _cached_emails_id, _cached_emails_list, _cached_emails_by_id, _cached_email_bm25
    emails = data.load_emails()
    with _email_store_lock:
        if (
            _cached_emails_id != id(emails)
            or _cached_emails_list is None
            or _cached_emails_by_id is None
            or _cached_email_bm25 is None
        ):
            by_id = {em["id"]: em for em in emails}
            texts = [data.email_text(em) for em in emails]
            bm25 = build_bm25_index(texts)
            _cached_emails_id = id(emails)
            _cached_emails_list = emails
            _cached_emails_by_id = by_id
            _cached_email_bm25 = bm25
        return _cached_emails_list, _cached_emails_by_id, _cached_email_bm25


def _format_email_header(em: Email) -> str:
    sender = em.get("from", "(unknown)")
    recipients = ", ".join(em.get("to") or []) or "(none)"
    date = em.get("date", "")
    subject = em.get("subject", "")
    thread_id = em.get("thread_id", "")
    reply_to = em.get("reply_to")
    header = (
        f"ID: {em['id']} | Thread: {thread_id}"
        + (f" | Reply-To: {reply_to}" if reply_to else "")
        + f"\nDate: {date}\nFrom: {sender}\nTo: {recipients}\nSubject: {subject}"
    )
    return header


def make_cardinal_tool_map(
    aux_lm: LMCallable,
    config: AgentConfig,
    doc_index_getter: Optional[Callable[[], Any]] = None,
    terminal_runner: Optional[Callable[[str], str]] = None,
    memory_remember: Optional[Callable[[str], str]] = None,
    memory_recall: Optional[Callable[[str], str]] = None,
) -> dict[str, ToolSpec]:
    """Build the dictionary of all 10 Cardinal ToolSpecs bound to this session's config."""

    def search_emails(query: str, k: int = 5) -> str:
        emails, _, bm25 = _get_email_store()
        hits = search_bm25(bm25, query, k=k)
        if not hits:
            return (
                f"No emails found in the 2001 email archive matching query: {query!r}. "
                "Try broader keywords, or if the question is about Cardinal Energy company policies, "
                "project briefs, org chart, products, or engineering docs, call search_docs."
            )
        blocks: list[str] = []
        for rank, (doc_idx, score) in enumerate(hits, start=1):
            em = emails[doc_idx]
            body = (em.get("body") or "").strip()
            preview = body if len(body) <= 600 else body[:600] + " ... [truncated; use read_email for full body]"
            blocks.append(
                f"[{rank}] (score={score:.2f}) {_format_email_header(em)}\nBody preview:\n{preview}"
            )
        return "\n\n---\n\n".join(blocks)

    def read_email(email_id: str) -> str:
        _, by_id, _ = _get_email_store()
        em = by_id.get(email_id.strip())
        if em is None:
            raise LookupError(f"Email {email_id!r} not found in archive.")
        body = em.get("body") or ""
        if len(body) > 12_000:
            body = body[:12_000] + "\n... [body truncated at 12,000 characters]"
        return f"{_format_email_header(em)}\n\n{body}"

    def email_qa(question: str) -> str:
        emails, _, bm25 = _get_email_store()

        def _search_fn(q: str, top_k: int) -> list[Email]:
            hits = search_bm25(bm25, q, k=top_k)
            return [emails[idx] for idx, _ in hits]

        res = answer_email_qa(question, _search_fn, aux_lm)
        ans = res.get("answer")
        support = res.get("support") or []
        if ans is None:
            return (
                "No answer found in the 2001 email archive. If this question is about Cardinal Energy's "
                "internal company documents, project briefs, org chart, products, engineering specs, or "
                "policies, call search_docs now."
            )
        return f"Answer: {ans}\nSupporting email IDs: {', '.join(support)}"

    def daily_digest(date: str) -> str:
        day_emails = data.emails_on(date.strip())
        return generate_daily_digest(day_emails, aux_lm)

    def search_docs(query: str, k: int = 5) -> str:
        idx = doc_index_getter() if doc_index_getter is not None else get_shared_doc_index()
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

    def read_doc(doc_id: str, start_line: int = 1) -> str:
        idx = doc_index_getter() if doc_index_getter is not None else get_shared_doc_index()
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

    def run_terminal(cmd: str) -> str:
        if terminal_runner is not None:
            return terminal_runner(cmd)
        res = sandbox.run_terminal(
            cmd,
            workspace=config.workspace,
            timeout=config.terminal_timeout,
        )
        if res.rejected:
            raise RuntimeError(f"Command rejected by sandbox: {res.reason}")
        if res.timed_out:
            raise RuntimeError(
                f"Command timed out after {config.terminal_timeout}s.\n"
                f"exit_code: {res.exit_code}\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}"
            )
        output = f"exit_code: {res.exit_code}\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}"
        if res.exit_code != 0:
            raise RuntimeError(output)
        return output

    def remember(fact: str) -> str:
        if memory_remember is not None:
            return memory_remember(fact)
        return f"Remembered: {fact}"

    def recall(query: str) -> str:
        if memory_recall is not None:
            return memory_recall(query)
        return "No memories stored."

    def ask_user(question: str) -> str:
        if config.user is None:
            raise RuntimeError("No interactive user is configured for this session.")
        return str(config.user.ask(question))

    specs = {
        "search_emails": cardinal_spec(
            "search_emails",
            "BM25 keyword search over the historical 2001 corporate email archive (26,278 emails). "
            "Returns the top-k matching emails with their ID, date, sender, recipients, subject, and body preview.",
            search_emails,
        ),
        "read_email": cardinal_spec(
            "read_email",
            "Read the full headers and body of a specific email from the 2001 email archive by its email_id (e.g. 'em-01553').",
            read_email,
        ),
        "email_qa": cardinal_spec(
            "email_qa",
            "Multi-hop question answering pipeline over the historical 2001 email archive. Best for questions "
            "specifically about 2001 emails, email threads, senders/recipients, or historical 2001 energy deals.",
            email_qa,
        ),
        "daily_digest": cardinal_spec(
            "daily_digest",
            "Generate a prioritized <300-word daily digest of all urgent and normal emails sent on a specific "
            "calendar date ('YYYY-MM-DD') in the 2001 email archive.",
            daily_digest,
        ),
        "search_docs": cardinal_spec(
            "search_docs",
            "BM25 search over the 24 internal Cardinal Energy company documents (employee handbook, HR/PTO/travel/expense "
            "policies, org chart and team leads, project briefs, product and pricing guides, engineering and firmware "
            "specs, security policies, memos, and announcements). Returns top-k short section snippets with doc_id, "
            "title, effective/posted date, and 1-based line numbers (start_line..end_line). Always call read_doc when a "
            "snippet is only a partial excerpt of the relevant section or superseding announcement.",
            search_docs,
        ),
        "read_doc": cardinal_spec(
            "read_doc",
            "Read a bounded line window (<= 1,000 tokens) of a Cardinal Energy company document by doc_id starting "
            "at 1-based start_line. Use the start_line from a search_docs snippet or 1 to read from the top.",
            read_doc,
        ),
        "run_terminal": cardinal_spec(
            "run_terminal",
            "Execute one shell command in the sandboxed workspace (which contains 'emails.jsonl' and 'docs/'). "
            "Only allowlisted programs (such as python3 and standard text utilities) are permitted; command "
            "substitution ($(...), `...`) and here-documents (<<) are rejected, so write multi-line Python "
            "scripts as python3 -c '...'.",
            run_terminal,
        ),
        "remember": cardinal_spec(
            "remember",
            "Save an important user fact, preference, team/role detail, or constraint to persistent memory "
            "across sessions.",
            remember,
        ),
        "recall": cardinal_spec(
            "recall",
            "Search persistent memory across sessions for facts or preferences matching the query.",
            recall,
        ),
        "ask_user": cardinal_spec(
            "ask_user",
            "Ask the user a clarifying question when their request is ambiguous (e.g., multiple matching "
            "policies, people, or dates) and wait for their response.",
            ask_user,
        ),
    }
    return specs


def resolve_session_tools(
    tools: Optional[list[ToolSpec]],
    config: AgentConfig,
    cardinal_map: dict[str, ToolSpec],
) -> list[ToolSpec]:
    """Assemble the exact list of ToolSpecs for a session according to Problem 8 rules."""
    if tools is None:
        return [cardinal_map[name] for name in CARDINAL_TOOLS]

    resolved = list(tools)
    existing_names = {spec.name for spec in resolved}

    if config.user is not None and "ask_user" not in existing_names:
        resolved.append(cardinal_map["ask_user"])
        existing_names.add("ask_user")

    if config.memory_dir is not None:
        for mem_tool in ("remember", "recall"):
            if mem_tool not in existing_names:
                resolved.append(cardinal_map[mem_tool])
                existing_names.add(mem_tool)

    return resolved
