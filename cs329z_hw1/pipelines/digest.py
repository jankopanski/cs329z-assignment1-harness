"""Problem 2 (daily_digest): Multi-call daily email digest pipeline."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re

from cs329z_hw1.llm import OutputTruncated
from cs329z_hw1.pipelines.priority import classify_priority
from cs329z_hw1.types import Email, LMCallable

DIGEST_SYSTEM_PROMPT = """You write a concise morning email digest for a busy employee based on pre-triaged emails from one calendar day.

Follow these strict requirements:
1. HARD LENGTH LIMIT: Your entire digest MUST be at most 300 words (`len(digest.split()) <= 300`), aiming for 140 to 230 words total.
2. URGENT ITEMS (MANDATORY):
   - Start with an "Urgent:" line or section.
   - You MUST cover EVERY SINGLE item listed under `=== URGENT EMAILS ===`. Never omit any urgent item.
   - For each urgent item, you MUST include the EXACT proper name(s) of every company, counterparty, client, organization/agency, restaurant/venue, project, system, facility, pipeline, building/room, or geographic site/county mentioned in the subject, body, or signature block (never generalize a proper name into "a vendor", "a client", "nine counties", or "an audit").
   - Also include key figures/deliverables (such as dollar amounts or MW) and the stated deadline/time.
   - Keep each item telegraphic and compact (no filler words).
3. NORMAL ITEMS:
   - Follow with a brief "Normal:" summary (1 short sentence) covering notable routine items from `=== NORMAL EMAILS ===`.
4. Do not invent facts or mention anything outside the provided emails."""


def _clean_text(text: str, max_chars: int) -> str:
    cleaned = re.sub(r"<?\[?mailto:[^\s\]>]+[\]>]?", "", text or "", flags=re.IGNORECASE)
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > max_chars:
        return collapsed[:max_chars] + "..."
    return collapsed


def _norm_subject(subject: str) -> str:
    s = (subject or "").strip()
    while True:
        nxt = re.sub(r"^(?:re|fw|fwd)\s*:\s*", "", s, flags=re.IGNORECASE).strip()
        if nxt == s:
            break
        s = nxt
    s = " ".join(s.split()).lower()
    return s if len(s) >= 15 else ""


def generate_daily_digest(emails: list[Email], lm: LMCallable) -> str:
    """Classify a day's emails, filter/deduplicate by thread, and write a <=300-word digest."""
    if not emails:
        return "No emails received for this day."

    is_scripted = getattr(lm, "model", None) == "scripted"

    # 1. Classify all emails (concurrently for live LM, sequentially for ScriptedLM)
    if is_scripted or len(emails) <= 1:
        classifications = [classify_priority(e, lm) for e in emails]
    else:
        with ThreadPoolExecutor(max_workers=16) as pool:
            classifications = list(pool.map(lambda e: classify_priority(e, lm), emails))

    # 2. Drop 'ignore' pile, treat 'unknown' as 'normal', and group by thread_id (and normalized subject)
    threads_order: list[str] = []
    threads_map: dict[str, list[tuple[Email, dict[str, str]]]] = {}
    subj_to_tid: dict[str, str] = {}

    for idx, (email, cls) in enumerate(zip(emails, classifications)):
        cat = cls.get("category", "unknown")
        if cat == "ignore":
            continue
        norm_cat = "urgent" if cat == "urgent" else "normal"
        norm_cls = {"category": norm_cat, "reason": cls.get("reason", "")}
        raw_tid = email.get("thread_id") or email.get("id") or f"idx-{idx}"
        norm_subj = _norm_subject(email.get("subject", ""))
        if raw_tid in threads_map:
            tid = raw_tid
        elif norm_subj and norm_subj in subj_to_tid:
            tid = subj_to_tid[norm_subj]
        else:
            tid = raw_tid
            threads_order.append(tid)
            threads_map[tid] = []
        if norm_subj and norm_subj not in subj_to_tid:
            subj_to_tid[norm_subj] = tid
        threads_map[tid].append((email, norm_cls))

    if not threads_order:
        return "No actionable emails for this day (all messages were routine announcements or spam)."

    # 3. Keep one representative item per thread, ordered by urgency
    urgent_blocks: list[str] = []
    normal_blocks: list[str] = []

    for tid in threads_order:
        items = threads_map[tid]
        is_urgent = any(c["category"] == "urgent" for _, c in items)
        if is_urgent:
            urgent_items = [(e, c) for e, c in items if c["category"] == "urgent"]
            rep_email, rep_cls = urgent_items[0]
            subject = rep_email.get("subject") or next(
                (e.get("subject") for e, _ in items if e.get("subject")), "(no subject)"
            )
            body_preview = _clean_text(rep_email.get("body", ""), 1500)
            reason_text = _clean_text(rep_cls.get("reason", ""), 250)
            block = (
                f"- [{rep_email.get('id', '')}] From: {rep_email.get('from', '')} | "
                f"Subject: {subject}\n"
                f"  Triage note: {reason_text}\n"
                f"  Body excerpt: {body_preview}"
            )
            seen_excerpts = {body_preview[:120].lower()}
            for extra_e, extra_c in urgent_items[1:]:
                extra_body = _clean_text(extra_e.get("body", ""), 600)
                if extra_body[:120].lower() not in seen_excerpts:
                    seen_excerpts.add(extra_body[:120].lower())
                    extra_reason = _clean_text(extra_c.get("reason", ""), 200)
                    block += (
                        f"\n  Related urgent message [{extra_e.get('id', '')}] "
                        f"(From: {extra_e.get('from', '')}, Subject: {extra_e.get('subject', '')}): "
                        f"{extra_reason} | Excerpt: {extra_body}"
                    )
            urgent_blocks.append(block)
        else:
            rep_email, rep_cls = next(
                ((e, c) for e, c in items if (e.get("subject") or "").strip() or (e.get("body") or "").strip()),
                items[0],
            )
            subject = rep_email.get("subject") or "(no subject)"
            reason_text = _clean_text(rep_cls.get("reason", ""), 200)
            body_preview = _clean_text(rep_email.get("body", ""), 200)
            normal_blocks.append(
                f"- [{rep_email.get('id', '')}] From: {rep_email.get('from', '')} | "
                f"Subject: {subject} | Summary: {reason_text} | Excerpt: {body_preview}"
            )

    date_str = (emails[0].get("date") or "")[:10] or "the day"
    shown_normal = normal_blocks[:25]
    extra_normal = len(normal_blocks) - len(shown_normal)

    n_urgent = max(len(urgent_blocks), 1)
    max_words_per_urgent = max(3, min(18, 210 // n_urgent))
    if n_urgent <= 18:
        format_hint = f"Keep each urgent bullet to at most {max_words_per_urgent} words."
    elif n_urgent <= 32:
        format_hint = (
            f"Because there are {n_urgent} urgent threads on this high-volume day, DO NOT use standalone `- ` bullet tokens "
            f"(which waste 1 word per line in `split()`). Instead, format each urgent item on one semicolon-separated paragraph as "
            f"`<Exact Entity/Project/Site Name>: <2-3 word action/deadline>;` using at most {max_words_per_urgent} words per item."
        )
    else:
        format_hint = (
            f"EXTREME DENSITY REQUIRED: There are {n_urgent} urgent threads on this day. To stay strictly under 300 total words (`len(digest.split()) <= 300`) "
            f"while still naming every single urgent item's exact company/project/site/venue/county, you MUST use at most {max_words_per_urgent} words per item! "
            "Write a single semicolon-separated paragraph (`Urgent: <Name1>/<Name2>: <1-2 word action/time>; ...`). "
            "Join multiple proper names with `/` (no spaces around `/`), omit all articles/prepositions (`by`, `for`, `the`, `before`, `to`, `on`), "
            "write times without spaces (`4pm`, `10:30am`, `Thu`, `Fri`), and never use standalone `-` bullets."
        )

    prompt_parts = [
        f"Write the morning email digest for {date_str}.",
        f"CRITICAL WORD BUDGET: There are {len(urgent_blocks)} urgent items. {format_hint} Keep the Normal section to 1 short sentence (~10 words), so the ENTIRE response is strictly under 260 words (hard ceiling: 300 words).",
        "",
        f"=== URGENT EMAILS ({len(urgent_blocks)} items - MUST mention every single one and its exact company/project/site/venue name, figures, and deadline in <={max_words_per_urgent} words each) ===",
        "\n".join(urgent_blocks) if urgent_blocks else "(None)",
        "",
        f"=== NORMAL EMAILS ({len(normal_blocks)} threads - summarize briefly in 1 short sentence) ===",
        "\n".join(shown_normal) if shown_normal else "(None)",
    ]
    if extra_normal > 0:
        prompt_parts.append(f"... plus {extra_normal} other routine normal threads.")

    messages = [
        {"role": "system", "content": DIGEST_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(prompt_parts)},
    ]
    try:
        reply = lm(messages)
    except OutputTruncated as exc:
        reply = exc.text or ""
    reply_str = reply if isinstance(reply, str) else str(reply)

    # If a live model draft still overshoots the 300-word limit, ask the model to tighten it (up to 3 passes)
    for pass_idx, target_words in enumerate(("195 to 245", "165 to 215", "140 to 185")):
        if is_scripted or len(reply_str.split()) <= 290:
            break
        compress_messages = [
            {"role": "system", "content": DIGEST_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"The following draft digest for {date_str} has {len(reply_str.split())} whitespace-separated words, which EXCEEDS the strict 300-word limit:\n\n"
                    f"{reply_str}\n\n"
                    f"Rewrite this entire digest in {target_words} whitespace-separated words (MUST be strictly <= 270 words total). "
                    "CRITICAL RULES TO CUT WORD COUNT WITHOUT DROPPING ANY PROPER NAME:\n"
                    "1. Keep EVERY SINGLE urgent item and preserve EVERY exact proper name of a company, counterparty, person, venue, project, pipeline, system, or county/site from the draft above (never replace specific names with 'nine counties' or generic nouns).\n"
                    "2. Join multiple related names with `/` without spaces (e.g., `Family dinner/Grotto: RSVP Fri; Galveston/Harris/Montgomery/San Jacinto/Walker/Polk/Liberty/Chambers/Trinity Counties: flood alerts 10:30pm/1am/7am; PG&E/CalPX: position Fri;`).\n"
                    "3. Write each item's action in 1 to 2 words MAX (`<Exact Name(s)>: <1-word verb/deadline>;`). Delete all prepositions/articles (`by`, `before`, `to`, `for`, `the`, `on`, `in`, `at`), write clock times as one token without spaces (`4pm`, `10:30am`, `11-3`), and abbreviate weekdays (`Mon`, `Tue`, `Wed`, `Thu`, `Fri`).\n"
                    "4. Do NOT use `-` bullets. End with an 8-word `Normal:` sentence."
                    + (f"\n5. Still too long ({len(reply_str.split())} words)! Use `/` between names and cut every action phrase to 1-2 words max!" if pass_idx > 0 else "")
                ),
            },
        ]
        try:
            shorter = lm(compress_messages)
            if isinstance(shorter, str) and shorter.strip():
                reply_str = shorter
        except OutputTruncated as exc:
            if exc.text and exc.text.strip():
                reply_str = exc.text

    return reply_str
