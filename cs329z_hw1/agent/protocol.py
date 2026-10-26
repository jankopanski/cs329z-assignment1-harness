"""Problem 6: Text-based tool-call protocol (rendering schemas, formatting calls, and parsing responses)."""

from __future__ import annotations

import json

from cs329z_hw1.types import ParsedResponse, ToolCall

OPEN_TAG = "[TOOL_CALL]"
CLOSE_TAG = "[/TOOL_CALL]"
_PARTIAL_OPEN_PREFIXES = tuple(OPEN_TAG[:i] for i in range(6, len(OPEN_TAG)))


def _describe_param(pname: str, pspec: dict, is_required: bool) -> str:
    ptype = pspec.get("type", "any")
    req_label = "required" if is_required else "optional"
    details = [f"type: {ptype}", req_label]
    if "enum" in pspec:
        details.append(f"allowed values: {pspec['enum']}")
    if "minimum" in pspec:
        details.append(f"min: {pspec['minimum']}")
    if "maximum" in pspec:
        details.append(f"max: {pspec['maximum']}")
    desc = pspec.get("description", "")
    suffix = f" — {desc}" if desc else ""
    return f"  - `{pname}` ({', '.join(details)}){suffix}"


def render_tools(schemas: list[dict]) -> str:
    """Render tool schemas and protocol instructions for the system prompt."""
    lines: list[str] = [
        "To invoke a tool, write a tool call block in your text response using the exact delimiters below, containing a single JSON object with keys `\"name\"` and `\"args\"`:",
        "",
        OPEN_TAG,
        '{"name": "<tool_name>", "args": {"<param_name>": <value>}}',
        CLOSE_TAG,
        "",
        "Formatting rules:",
        f"1. Write at most ONE `{OPEN_TAG} ... {CLOSE_TAG}` block per response. After the `{CLOSE_TAG}` tag, stop: do not write a second call or a [FINAL_ANSWER] in the same response.",
        f"2. Always include both `{OPEN_TAG}` and `{CLOSE_TAG}` with valid JSON between them. Never state that you will look something up or call a tool without including the `{OPEN_TAG} ... {CLOSE_TAG}` block in the same reply.",
        "3. `\"args\"` must be a JSON object (`{}`) containing only the declared parameters for that tool, with all required parameters present and using exact JSON types (numbers unquoted, strings double-quoted with escaped `\\\"` and `\\\\`).",
        "4. If a tool has no parameters, use `\"args\": {}`.",
        f"5. If no tool call is needed and you are giving a final answer to the user, reply without `{OPEN_TAG}` or `{CLOSE_TAG}`.",
        "",
        "Available tools:",
        "",
    ]

    if not schemas:
        lines.append("(No tools available.)")
        return "\n".join(lines)

    for schema in schemas:
        name = schema.get("name", "")
        description = schema.get("description", "")
        params = schema.get("parameters", {})
        props = params.get("properties", {}) if isinstance(params, dict) else {}
        req = set(params.get("required", [])) if isinstance(params, dict) else set()
        lines.append(f"* `{name}`: {description}")
        if props:
            for pname, pspec in props.items():
                lines.append(_describe_param(pname, pspec if isinstance(pspec, dict) else {}, pname in req))
        else:
            lines.append("  - (no parameters; pass `\"args\": {}`)")
        lines.append("")

    return "\n".join(lines).rstrip()


def format_tool_call(text: str, call: ToolCall) -> str:
    """Format an assistant reply containing optional prose ``text`` and ``call`` without mutating ``call``."""
    payload = json.dumps({"name": call.name, "args": call.args}, ensure_ascii=False)
    block = f"{OPEN_TAG}\n{payload}\n{CLOSE_TAG}"
    cleaned_text = (text or "").strip()
    if cleaned_text:
        return f"{cleaned_text}\n\n{block}"
    return block


def _skip_ws_and_fence_open(s: str, idx: int) -> int:
    n = len(s)
    while idx < n and s[idx].isspace():
        idx += 1
    if s.startswith("```", idx):
        idx += 3
        while idx < n and s[idx].isalpha():
            idx += 1
        while idx < n and s[idx].isspace():
            idx += 1
    return idx


def _skip_ws_and_fence_close(s: str, idx: int) -> int:
    n = len(s)
    while idx < n and s[idx].isspace():
        idx += 1
    if s.startswith("```", idx):
        idx += 3
        while idx < n and s[idx].isspace():
            idx += 1
    return idx


def parse_response(text: str) -> ParsedResponse:
    """Parse one assistant reply into ``ParsedResponse(text, tool_call, error)`` without ever raising."""
    try:
        raw = text if isinstance(text, str) else str(text or "")
    except Exception:
        return ParsedResponse(text="", tool_call=None, error="Response could not be converted to string.")

    open_idx = raw.find(OPEN_TAG)
    if open_idx == -1:
        if CLOSE_TAG in raw:
            cleaned = raw.replace(CLOSE_TAG, "").strip()
            return ParsedResponse(
                text=cleaned,
                tool_call=None,
                error=f"Malformed tool call: found closing {CLOSE_TAG} without an opening {OPEN_TAG} tag.",
            )
        rstripped = raw.rstrip()
        for prefix in _PARTIAL_OPEN_PREFIXES:
            if rstripped.endswith(prefix):
                prose = rstripped[: -len(prefix)].strip()
                return ParsedResponse(
                    text=prose,
                    tool_call=None,
                    error=f"Truncated tool call: response ended mid-{OPEN_TAG} tag.",
                )
        return ParsedResponse(text=raw.strip(), tool_call=None, error=None)

    if CLOSE_TAG in raw[:open_idx]:
        return ParsedResponse(
            text=raw[:open_idx].replace(CLOSE_TAG, "").strip(),
            tool_call=None,
            error=f"Malformed tool call: found closing {CLOSE_TAG} before opening {OPEN_TAG} tag.",
        )

    prefix_prose = raw[:open_idx].strip()
    json_start = _skip_ws_and_fence_open(raw, open_idx + len(OPEN_TAG))

    if json_start >= len(raw):
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Truncated tool call: {OPEN_TAG} tag was opened but no JSON payload or closing {CLOSE_TAG} followed.",
        )

    if raw[json_start] != "{":
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Malformed tool call: expected a JSON object starting with '{{' inside {OPEN_TAG}...{CLOSE_TAG}.",
        )

    decoder = json.JSONDecoder()
    try:
        obj, json_end = decoder.raw_decode(raw, json_start)
    except Exception as exc:
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Malformed or truncated JSON inside {OPEN_TAG}: {exc}. Ensure valid JSON followed by {CLOSE_TAG}.",
        )

    after_json = _skip_ws_and_fence_close(raw, json_end)
    if not raw.startswith(CLOSE_TAG, after_json):
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Truncated or malformed tool call: missing closing {CLOSE_TAG} tag immediately after the JSON object.",
        )

    close_end = after_json + len(CLOSE_TAG)
    trailing = raw[close_end:]

    # Reject a second tool call anywhere after the first closing tag
    if OPEN_TAG in trailing or CLOSE_TAG in trailing:
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=(
                f"Your reply contained {raw.count(OPEN_TAG)} {OPEN_TAG} blocks, so none of them was run. "
                f"Reply with exactly one {OPEN_TAG} block and nothing after it; you will get its result "
                f"before you make the next call. Never put a {OPEN_TAG} and a [FINAL_ANSWER] in the same reply."
            ),
        )

    if not isinstance(obj, dict):
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Malformed tool call: payload inside {OPEN_TAG} must be a JSON object.",
        )

    name = obj.get("name")
    if not isinstance(name, str) or not name.strip():
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Malformed tool call: JSON object inside {OPEN_TAG} must have a non-empty string 'name'.",
        )

    if "args" in obj:
        args = obj["args"]
        allowed_keys = {"name", "args"}
    elif "arguments" in obj:
        args = obj["arguments"]
        allowed_keys = {"name", "arguments"}
    else:
        args = {}
        allowed_keys = {"name"}

    if not isinstance(args, dict):
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Malformed tool call: 'args' for tool {name!r} must be a JSON object (dict), got {type(args).__name__}.",
        )

    extra_keys = set(obj.keys()) - allowed_keys
    if extra_keys:
        return ParsedResponse(
            text=prefix_prose,
            tool_call=None,
            error=f"Malformed tool call: unexpected keys {sorted(extra_keys)} in {OPEN_TAG} object; only 'name' and 'args' are allowed.",
        )

    combined_prose = (raw[:open_idx] + trailing).strip()
    return ParsedResponse(
        text=combined_prose,
        tool_call=ToolCall(name=name, args=args),
        error=None,
    )
