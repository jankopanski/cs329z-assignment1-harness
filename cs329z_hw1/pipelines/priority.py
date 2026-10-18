"""Problem 1 (priority): Single-call email priority classification."""

from __future__ import annotations

from datetime import datetime
import json
import re
from typing import Any

from cs329z_hw1.llm import OutputTruncated
from cs329z_hw1.types import Email, LMCallable

VALID_CATEGORIES = ("urgent", "normal", "ignore")

SYSTEM_PROMPT = """You classify emails into one of three priority categories: "urgent", "normal", or "ignore".

Judge every email strictly from the point of view of the person it is addressed to (the `To` field), at the time it was sent (`Date` field). The question is what that recipient should do with the message, not how important the topic is to the company in general.

## Rubric

1. "urgent":
   The recipient has to act or decide soon. BOTH of the following must be true:
   a) The email asks the recipient to do something, or reports a live problem that the recipient is responsible for (e.g., an outage, a failed payment, a customer or manager escalating an issue, an approval/signature needed from the recipient).
   b) There is time pressure: the email states or clearly implies that the action is needed the same day, the next working day, or by a stated deadline no more than two working days away. (A working day is Monday to Friday, counted from the email's date. For example, from Friday, the next working day is Monday and two working days away is Tuesday.) Time pressure is also clearly implied without a clock time when the sender is actively blocked right now (e.g., stuck on conference calls or waiting on the line and urgently pleading for the recipient to call someone or send information right away).

2. "normal":
   Legitimate work or personal mail written for this recipient or for a small working group, with no deadline in the next two working days. This includes:
   - Status updates and FYIs directed to the recipient or a small team (including new contact details or address changes)
   - Ordinary questions or logistics/planning requests without an immediate deadline
   - Documents sent for review without a deadline within two working days
   - Meeting scheduling or invitations for later dates
   - Replies in an ongoing work discussion
   - Personal or social notes from friends, colleagues, or family the recipient knows
   - Automated notices that ask this specific recipient to act (e.g., an expense report waiting for their approval) when there is no deadline within two working days

3. "ignore":
   Mail the recipient can leave unread at no cost:
   - Advertising, marketing, and spam from vendors or external services
   - Newsletters, industry news digests, and press roundups
   - Announcements sent to large employee lists or all-staff (events, bake sales, training offerings, facilities/building notices, general policy blasts)
   - Automated notifications that do not require the recipient to do anything

## Tie-Breaking Rules
- The wording alone does not decide the label. An email with "URGENT" in the subject that asks nothing of the recipient is NOT "urgent". A calm email that says "I need your signature by 3:00 PM today" IS "urgent".
- Standing updates with phrases like "Effective immediately" (such as a new email address, phone number, or routing instruction for future correspondence) are "normal" FYIs, not "urgent", because they do not require an immediate one-off task today.
- A request with a deadline more than two working days away, or an ordinary planning question (e.g., asking for extra desks or equipment) where a nearby day is only mentioned as when someone else will send an update, is "normal".
- Mass mailings and advertising are "ignore" even when they use words like "act now", "urgent", or "important", because nothing is asked of this recipient in particular.
- A short personal or social message from someone the recipient knows is "normal", not "ignore".

## Output Format
Respond with a single JSON object on one line containing two keys:
1. "reason": A concise one-sentence explanation of why this category applies to the recipient.
2. "category": Exactly one of "urgent", "normal", or "ignore".

Example output:
{"reason": "The sender asks the recipient to approve a wire transfer by 1:00 PM today to avoid a penalty.", "category": "urgent"}"""

_FINAL_TAG_RE = re.compile(
    r"(?:^|\n)\s*(?:final(?:\s+answer|\s+category|\s+label)?|category|label|priority)\s*:\s*[\"']?(urgent|normal|ignore)[\"']?\s*\.?\s*$",
    re.IGNORECASE,
)
_WORD_LABEL_RE = re.compile(r"\b(urgent|normal|ignore)\b", re.IGNORECASE)


def _format_date_with_weekday(date_str: str) -> str:
    if not date_str:
        return "(unknown date)"
    try:
        iso_str = date_str[:-1] + "+00:00" if date_str.endswith("Z") else date_str
        dt = datetime.fromisoformat(iso_str)
        return f"{date_str} ({dt.strftime('%A')})"
    except Exception:
        return date_str


def _format_email_prompt(email: Email) -> str:
    sender = email.get("from", "")
    recipients = ", ".join(email.get("to") or [])
    date_display = _format_date_with_weekday(email.get("date", ""))
    subject = email.get("subject", "")
    body = email.get("body", "")
    if len(body) > 8000:
        body = body[:6000] + "\n...[truncated]...\n" + body[-2000:]

    return (
        f"From: {sender}\n"
        f"To: {recipients}\n"
        f"Date: {date_display}\n"
        f"Subject: {subject}\n\n"
        f"{body}"
    )


def _try_parse_json_dict(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if not stripped:
        return None
    # Try direct JSON parse if it starts with '{'
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    # Try finding a JSON object block in the text
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(stripped[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _ensure_non_empty_reason(reason: Any, fallback_text: str, category: str) -> str:
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    if fallback_text and fallback_text.strip():
        cleaned = " ".join(fallback_text.strip().split())
        return cleaned[:300]
    return f"Classified as {category}."


def parse_priority_reply(reply: str) -> dict[str, str]:
    """Parse an arbitrary model reply into {'category': ..., 'reason': ...}."""
    if not isinstance(reply, str) or not reply.strip():
        return {
            "category": "unknown",
            "reason": "The model returned an empty response with no priority label.",
        }

    # 1. Check for a JSON object response
    json_obj = _try_parse_json_dict(reply)
    if json_obj is not None:
        lower_map = {str(k).lower(): v for k, v in json_obj.items()}
        raw_cat = lower_map.get("category", lower_map.get("label", lower_map.get("priority")))
        raw_reason = lower_map.get(
            "reason", lower_map.get("why", lower_map.get("explanation", ""))
        )
        if isinstance(raw_cat, str):
            norm_cat = raw_cat.strip().lower()
            if norm_cat in VALID_CATEGORIES:
                return {
                    "category": norm_cat,
                    "reason": _ensure_non_empty_reason(raw_reason, reply, norm_cat),
                }
            # Explicitly invalid category in JSON (e.g., {"label": "high"})
            return {
                "category": "unknown",
                "reason": _ensure_non_empty_reason(raw_reason, reply, "unknown"),
            }

    # 2. Check for an explicit trailing tag like "Final: normal" or "Category: urgent"
    tag_match = _FINAL_TAG_RE.search(reply.strip())
    if tag_match:
        cat = tag_match.group(1).lower()
        prefix = reply.strip()[: tag_match.start()].strip()
        return {
            "category": cat,
            "reason": _ensure_non_empty_reason(prefix, reply, cat),
        }

    # 3. Fallback: check whole-word occurrences of the three valid categories
    matches = [m.lower() for m in _WORD_LABEL_RE.findall(reply)]
    distinct = set(matches)
    if len(distinct) == 1:
        cat = next(iter(distinct))
        return {
            "category": cat,
            "reason": _ensure_non_empty_reason(reply, reply, cat),
        }

    return {
        "category": "unknown",
        "reason": _ensure_non_empty_reason(
            reply,
            reply,
            "unknown",
        ),
    }


def classify_priority(email: Email, lm: LMCallable) -> dict[str, str]:
    """Classify one email for its recipient using a single LM call."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _format_email_prompt(email)},
    ]
    try:
        reply = lm(messages)
    except OutputTruncated as exc:
        reply = exc.text or ""
    return parse_priority_reply(reply)
