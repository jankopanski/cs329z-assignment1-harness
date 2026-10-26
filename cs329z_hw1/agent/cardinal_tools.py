"""Problem 8: Assembly and implementation of the 10 Cardinal tools."""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from cs329z_hw1 import data
from cs329z_hw1.agent.doc_search import (
    format_read_doc_output,
    format_search_docs_output,
)
from cs329z_hw1.agent.memory import recall_facts, remember_fact
from cs329z_hw1.agent.terminal import execute_terminal_tool
from cs329z_hw1.cardinal import CARDINAL_TOOLS, cardinal_spec
from cs329z_hw1.pipelines.bm25 import BM25Index, build_bm25_index, search_bm25
from cs329z_hw1.pipelines.digest import generate_daily_digest
from cs329z_hw1.pipelines.email_qa import answer_email_qa
from cs329z_hw1.types import AgentConfig, Email, LMCallable, ToolResult, ToolSpec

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


def tool_search_emails(query: str, k: int = 5) -> str:
    """BM25 search over the 2001 email archive."""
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


def tool_read_email(email_id: str) -> str:
    """Read a single email from the 2001 email archive by ID."""
    _, by_id, _ = _get_email_store()
    em = by_id.get(email_id.strip())
    if em is None:
        raise LookupError(f"Email {email_id!r} not found in archive.")
    body = em.get("body") or ""
    if len(body) > 12_000:
        body = body[:12_000] + "\n... [body truncated at 12,000 characters]"
    return f"{_format_email_header(em)}\n\n{body}"


def tool_email_qa(question: str, aux_lm: LMCallable) -> str:
    """Multi-hop QA over the 2001 email archive using aux_lm."""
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


def tool_daily_digest(date: str, aux_lm: LMCallable) -> str:
    """Generate a prioritized daily email digest for ``date`` using ``aux_lm``."""
    day_emails = data.emails_on(date.strip())
    return generate_daily_digest(day_emails, aux_lm)


def tool_run_terminal(cmd: str, config: AgentConfig) -> ToolResult:
    """Execute one command in the sandboxed workspace."""
    return execute_terminal_tool(cmd, config)


def tool_remember(fact: str, config: AgentConfig, aux_lm: LMCallable) -> str:
    """Store or update one user fact in persistent memory (aux_lm resolves conflicts)."""
    return remember_fact(config.memory_dir, fact, aux_lm)


def tool_recall(query: str, config: AgentConfig) -> str:
    """Search persistent memory for facts matching ``query``."""
    return recall_facts(config.memory_dir, query)


def tool_ask_user(question: str, config: AgentConfig) -> str:
    """Ask the interactive user a clarifying question."""
    if config.user is None:
        raise RuntimeError("No interactive user is configured for this session.")
    return str(config.user.ask(question))


def make_cardinal_tool_map(
    aux_lm: LMCallable,
    config: AgentConfig,
    doc_index_getter: Optional[Callable[[], Any]] = None,
    terminal_runner: Optional[Callable[[str], str]] = None,
    memory_remember: Optional[Callable[[str], str]] = None,
    memory_recall: Optional[Callable[[str], str]] = None,
) -> dict[str, ToolSpec]:
    """Build the dictionary of all 10 Cardinal ToolSpecs bound to this session's config."""
    return {
        "search_emails": cardinal_spec(
            "search_emails",
            "BM25 keyword search over the historical 2001 corporate email archive (26,278 emails). "
            "Returns the top-k matching emails with their ID, date, sender, recipients, subject, and body preview.",
            tool_search_emails,
        ),
        "read_email": cardinal_spec(
            "read_email",
            "Read the full headers and body of a specific email from the 2001 email archive by its email_id (e.g. 'em-01553').",
            tool_read_email,
        ),
        "email_qa": cardinal_spec(
            "email_qa",
            "Multi-hop question answering pipeline over the historical 2001 email archive. Best for questions "
            "specifically about 2001 emails, email threads, senders/recipients, or historical 2001 energy deals. "
            "It reads only a few matching emails, so it cannot count or list all matching emails; use run_terminal for counts.",
            lambda question: tool_email_qa(question, aux_lm),
        ),
        "daily_digest": cardinal_spec(
            "daily_digest",
            "Generate a prioritized <300-word daily digest of all urgent and normal emails sent on a specific "
            "calendar date ('YYYY-MM-DD') in the 2001 email archive.",
            lambda date: tool_daily_digest(date, aux_lm),
        ),
        "search_docs": cardinal_spec(
            "search_docs",
            "BM25 search over the 24 internal Cardinal Energy company documents (employee handbook, HR/PTO/travel/expense "
            "policies, org chart and team leads, project briefs, product and pricing guides, engineering and firmware "
            "specs, security policies, memos, and announcements). Returns top-k short section snippets with doc_id, "
            "title, effective/posted date, and 1-based line numbers (start_line..end_line). Always call read_doc when a "
            "snippet is only a partial excerpt of the relevant section or superseding announcement.",
            lambda query, k=5: format_search_docs_output(
                query, k=k, index=doc_index_getter() if doc_index_getter is not None else None
            ),
        ),
        "read_doc": cardinal_spec(
            "read_doc",
            "Read a bounded line window (<= 1,000 tokens) of a Cardinal Energy company document by doc_id starting "
            "at 1-based start_line. Use the start_line from a search_docs snippet or 1 to read from the top.",
            lambda doc_id, start_line=1: format_read_doc_output(
                doc_id, start_line=start_line, index=doc_index_getter() if doc_index_getter is not None else None
            ),
        ),
        "run_terminal": cardinal_spec(
            "run_terminal",
            "Execute one shell command in the sandboxed workspace (which contains 'emails.jsonl' and 'docs/'). "
            "Use this tool (e.g. python3 -c '...') whenever a question requires exact counting, filtering, sorting, "
            "ranking, or statistical computation over 'emails.jsonl' (each line is a JSON object with keys: "
            "'id', 'thread_id', 'date', 'from', 'to' [list of addresses], 'subject', 'body', 'reply_to'). "
            "Only allowlisted programs (python3, sed, awk, grep, head, tail, wc, sort, uniq, jq, etc.) are permitted; "
            "command substitution ($(...), `...`) and here-documents (<<) are rejected.",
            terminal_runner if terminal_runner is not None else (lambda cmd: tool_run_terminal(cmd, config)),
        ),
        "remember": cardinal_spec(
            "remember",
            "Save or update an important user fact, preference, team/role detail, location, employee number, "
            "cost center, or terminology definition (e.g. what the user means by 'the spec') to persistent "
            "memory across sessions. Call this tool immediately whenever the user shares a personal detail or "
            "preference for future reference, or corrects an earlier fact.",
            memory_remember if memory_remember is not None else (lambda fact: tool_remember(fact, config, aux_lm)),
        ),
        "recall": cardinal_spec(
            "recall",
            "Search persistent memory across sessions for stored user facts, team/role details, codes, or "
            "preferences matching the query.",
            memory_recall if memory_recall is not None else (lambda query: tool_recall(query, config)),
        ),
        "ask_user": cardinal_spec(
            "ask_user",
            "Ask the user a clarifying question when you cannot answer correctly without a detail only they "
            "know: which of several matching policies, documents, people, or dates they mean, or a missing "
            "detail that changes the answer. Do not ask for information already given in this conversation "
            "or listed under Persistent User Memory.",
            lambda question: tool_ask_user(question, config),
        ),
    }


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
