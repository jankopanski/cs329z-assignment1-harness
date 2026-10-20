# CS329Z Assignment 1 — Design Memo Notes (Problem 17)

This file tracks draft answers and supporting evidence for the **10 questions of Problem 17 (`design_memo`)** (handout page 24, max 2 pages in 11-point type).

---

### Q1. Your retriever (Problem 3 (`bm25`)): run a few queries of your own with `show bm25`. What did the ranking get wrong, and why?

We ran diagnostic queries on the 26,278-email archive using `uv run python -m cs329z_hw1.show bm25` and observed four distinct failure modes of bag-of-words BM25 with `tokenize()` (`[a-z0-9]+`):

1. **Outdated Information Ranked #1 via False Term Attachment (`"how many desks does Basin Analytics need"`):**
   - **What went wrong:** Rank #1 (`em-20982`, score `33.766`, sent Aug 13) states the initial plan of **22 desks** (`"Your new space is on the 9th floor, northwest corner, 22 desks"`), outranking Rank #2 (`em-21318`, score `30.656`, sent Aug 14: `"We have 24 people now, not 22... Can we get two more desks?"`) and Rank #3 (`em-21418`, score `30.504`, sent Aug 14: `"I can get you 24 desks"`), which establish the true updated answer (**24 desks**).
   - **Why:** First, BM25 has **no syntactic attachment**: `em-20982` gets a score boost for matching the query token `"need"`, even though `"need"` appears in an unrelated sentence (`"I need a seating chart from you by August 17"`), whereas `em-21318` asks `"Can we get two more desks?"` without the literal word `"need"`. Second, BM25 has **no temporal/thread-order awareness**, so it cannot know that a later reply (`Aug 14`) supersedes an earlier message (`Aug 13`).

2. **Single-Term Dominance + No Word-Root Normalization / Stemming (`"Bulrush Bend repair"`):**
   - **What went wrong:** Rank #1 (`em-08149`, score `40.641`) is the relevant email about the Bulrush Bend meter station leak. However, Rank #2 (`em-04136`, score `11.018`) and Rank #3 (`em-04039`, score `10.662`) are **National Weather Service Flash Flood Warnings** for Houston (`"FLASH FLOOD WARNING UNTIL 11:30 A.M. CT THURSDAY, JUNE 7 FOR 77006"`), unrelated to pipeline repairs.
   - **Why:** The flood warnings repeatedly mention **Fort Bend County** (`"bend"`, $\text{IDF} = 6.23$). Because BM25 sums term weights independently without requiring multi-term conjunction or phrase proximity, repeating one moderately rare query token (`"bend"`) outscores actual pipeline maintenance emails that use inflected forms like `"repairs"` or `"repaired"` (which fail to match `"repair"` because `tokenize()` performs exact string matching without **stemming** or **lemmatization**—reducing word variants like `repairs`/`repaired` to their shared root `repair`).

3. **Polysemy / Word-Sense Ambiguity + Short-Document Length Bias (`"who approved the Orlin Valley wire"`):**
   - **What went wrong:** Rank #1 (`em-08125`, score `35.565`) is the target email (`"Margin call from Orlin Valley Gas - need approval this morning"`). However, Rank #2 (`em-19029`, score `16.757`) is an Industrialinfo.com advisory sent via **Business Wire**, and Rank #3 (`em-00728`, score `14.889`, length 31 tokens) is a pharmaceutical press release (`"**PRESS RELEASE** Zyprexa Approved for Treatment of Schizophrenia in Japan"`) sent over **Business Wire**.
   - **Why:** First, `"approved"` in the query fails to match `"approval"` in `em-08125` because tokens are not normalized to a common root. Second, `"wire"` (intended as a bank wire transfer) matches `"Business Wire"` (the news agency), and `"approved"` matches FDA drug approval. Because `em-00728` is very short ($|d| = 31 \ll \text{avgdl} = 302.9$), BM25's length normalization $k_1\left(1 - b + b\frac{|d|}{\text{avgdl}}\right)$ heavily boosts its score for matching `"approved"` + `"wire"`.

4. **Multi-Hop Entity Disconnect (`"Basin Analytics move cost"` $\rightarrow$ `"Stanhope Van Lines"`):**
   - **What went wrong:** Suppose we want to know how much the Basin Analytics office move cost, so we run `show bm25 "Basin Analytics move cost"`. BM25 returns `em-20982`, `em-21713`, `em-21318`, and `em-21418` (the scheduling emails for the Basin Analytics move, none of which state a dollar amount), and **completely misses `em-25664`**, the email that actually holds the answer (`"Stanhope Van Lines sent their final bill for last Friday's job. It comes to $7,840"`).
   - **Why:** The answer is split across two emails linked by an intermediate entity:
     - **Email 1 (`em-20982`):** Says the **Basin Analytics** move is being handled by the moving company **Stanhope Van Lines** (no price mentioned).
     - **Email 2 (`em-25664`):** Gives the **$7,840** final bill from **Stanhope Van Lines**, but refers to the move only as `"last Friday's job"`—it never mentions the words `"Basin"`, `"Analytics"`, `"move"`, or `"cost"`.
     Because `em-25664` shares **zero** tokens with `"Basin Analytics move cost"`, a single BM25 search cannot retrieve it; finding it requires a second hop (`show bm25 "Stanhope Van Lines"`). (And when we run `"Stanhope Van Lines"`, because BM25 splits multi-word proper names into independent tokens `["stanhope", "van", "lines"]`, Ranks #3–#5 are unrelated emails about `"Karen Van Pelt"`, restaurant `"Van Loc"`, and `"Steve Van Hooser"` that merely match the token `"van"`.)

---

### Q2. Your tool-call protocol (Problem 6 (`tool_protocol`)): describe the format you settled on and what led you to it.

We settled on a **square-bracket delimited JSON envelope** at the end of the assistant's reply, paired with a **lexer-driven parser (`json.JSONDecoder().raw_decode`)** and **human-readable parameter bullet lists** in `render_tools`:

```text
Optional natural-language prose for the user.

[TOOL_CALL]
{"name": "<tool_name>", "args": {"<param_name>": <value>}}
[/TOOL_CALL]
```

**What led us to this design (three concrete requirements and empirical failure modes on `openai/gpt-6-luna`):**

1. **Why a JSON payload inside explicit open/close delimiters (`[TOOL_CALL]` ... `[/TOOL_CALL]`):**
   - **Exact type fidelity:** Inside the delimiters, a standard JSON object `{"name": ..., "args": {...}}` preserves exact JSON types (`1`, `1.5`, `"1"`, `true`, `null`, nested dicts/arrays) and standard escaping (`\"`, `\\`, `\n`) without custom type-coercion rules.
   - **Character-level truncation safety:** Requiring the explicit closing tag `[/TOOL_CALL]` after the JSON object guarantees that if a model reply is cut off at *any* character before the final `]` of `[/TOOL_CALL]` (even right after a valid value inside `args`), the parser detects the missing closing delimiter and reports `tool_call=None, error="..."` instead of silently executing a partial argument dictionary.

2. **Why `json.JSONDecoder().raw_decode()` instead of regex extraction:**
   - A naive regex like `\[TOOL_CALL\](.*?)\[/TOOL_CALL\]` breaks whenever a tool argument itself contains a quoted tool call (e.g., `write_note` saving a quote of an earlier formatted call in `test_round_trip_when_an_argument_contains_a_formatted_call`): the non-greedy regex stops early at the inner `[/TOOL_CALL]` inside the JSON string literal, and a naive tag count falsely rejects the reply as containing two tool calls.
   - Instead, after locating `[TOOL_CALL]`, our parser calls `json.JSONDecoder().raw_decode(raw, json_start)`. Because `raw_decode` is a full JSON lexer that tracks quoted string literals and `\"` escapes, any `[TOOL_CALL]` or `[/TOOL_CALL]` inside an argument string is consumed as string data. The parser then checks that `[/TOOL_CALL]` immediately follows `json_end`, and only scans for a second `[TOOL_CALL]` *after* the outer `[/TOOL_CALL]`.

3. **Why `[TOOL_CALL]...[/TOOL_CALL]` and human-readable parameter bullets instead of XML `<tool_call>` and raw JSON Schema (`2/5` $\rightarrow$ `15/20` $\rightarrow$ `20/20` live):**
   - **Attempt 1 (`<tool_call>...</tool_call>`, `2/5` on slice):** `<tool_call>` collided with reserved tool-calling special tokens in the OpenRouter/serving layer behind `openai/gpt-6-luna`, causing corrupted duplicate closing tags (`</tool_call> \n}\n</tool_call>`) on `req-01` and empty `content=""` on `req-02`.
   - **Attempt 2 (`<cardinal_tool_call>` + raw `Parameters JSON Schema: {...}`, `15/20` live):** On 4 of the 20 requests (`req-12`, `req-13`, `req-15`, `req-19`), `gpt-6-luna` (`openai-responses-v1`) returned `choice.message.content == ""` (`14–15` encrypted reasoning tokens, `0` visible tokens), and on `req-20` it stopped after writing `"I'll run the tool..."`. Inspecting the raw API response revealed why: formatting tool definitions as raw `{"type": "object", "properties": ..., "additionalProperties": false}` JSON Schemas triggered the model's native function-calling RLHF pathway (`to=functions.*` commentary channel), which OpenRouter silently drops when `LM` calls the API without a `tools=` parameter. Furthermore, angle-bracket tags (`<<<TOOL_CALL>>>`) caused the model to hallucinate a fake chat-template tag `</|assistant|>` after the call instead of emitting its real EOS stop token (`OutputTruncated` at `4096` tokens).
   - **Final design (`[TOOL_CALL]...[/TOOL_CALL]` + readable bullet parameter specs, `20/20` live):** Switching from angle brackets to square brackets `[TOOL_CALL]...[/TOOL_CALL]` and rendering each tool's parameters as readable markdown bullets (`- param (type: string, required, allowed values: [...])`) stopped the model from routing to its disabled native function-call channel or corrupting its EOS token, achieving **20 / 20 (100%)** on `test_live_model_writes_correct_calls` and **60 / 60** on deterministic tests.

### Q3. Your termination rule (Problem 7 (`agent_loop`)): what does your loop do when the model says it will call a tool ("I'll look that up") but writes no call?
Our ReAct loop in [`cs329z_hw1/agent/session.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/session.py) uses a **two-layer hybrid termination rule** combining an explicit `[FINAL_ANSWER]...[/FINAL_ANSWER]` completion protocol with an **unfulfilled-action guard** (`_is_unfulfilled_action_promise`):

1. **Explicit `[FINAL_ANSWER]` Completion Marker:**
   - The system prompt instructs the model that every turn must either emit a `[TOOL_CALL]...[/TOOL_CALL]` block or wrap its final answer to the user in `[FINAL_ANSWER]...[/FINAL_ANSWER]` (and explicitly forbids announcing a lookup without including the `[TOOL_CALL]` block in the same reply).
   - If `parse_response(reply)` returns `tool_call=None` and `error=None` and the reply contains `[FINAL_ANSWER]`, `_extract_final_answer` strips the `[FINAL_ANSWER]` tags for `AgentResult.text` (preserving the raw reply in the `"assistant"` transcript event) and finishes immediately with `status="done"`.

2. **What happens when the model writes `"I'll look that up"` (or an empty reply) with no `[TOOL_CALL]` and no `[FINAL_ANSWER]`:**
   - When neither `[TOOL_CALL]` nor `[FINAL_ANSWER]` is present on a live model turn with remaining turn/token budget, `_is_unfulfilled_action_promise(cleaned_text)` checks whether the reply is empty (`""`) or a short ($\le 240$ chars) first-person future-tense action announcement (`\b(?:I'll|I will|I am going to|I'm going to|Let me|Let's)\s+(?:now\s+|first\s+|quickly\s+|just\s+)?(?:look|search|check|run|call|read|query|find|fetch|use|inspect|execute)\b`, or a preamble ending with `:` such as `"I will look up the extension:"`).
   - Instead of terminating prematurely and returning `"I'll look that up"` to the user as if the task were complete, the loop gives the model **one bounded continuation nudge** (`action_promise_nudges < 1`, reset after any valid tool call):
     1. It appends an `"error"` event to the transcript:
        `"You stated that you would look something up or call a tool (or returned an empty reply), but you did not include a [TOOL_CALL]...[/TOOL_CALL] block. Please emit the [TOOL_CALL]...[/TOOL_CALL] block now, or wrap your final response in [FINAL_ANSWER]...[/FINAL_ANSWER]."`
     2. It continues the loop (without incrementing `consecutive_malformed`, so a conversational reply can never cause a spurious `status="malformed"` abort) so the error is fed back to the model in the next call (`[ERROR]...[/ERROR]`), prompting it to emit the actual `[TOOL_CALL]` block.
   - Conversely, if the model is a `ScriptedLM` in deterministic tests, or if a tagless reply is a complete, non-empty statement that does *not* match an unfulfilled action promise (or if the model still replies with plain text after being nudged once), the loop accepts it cleanly with `status="done"`.

### Q4. Your search tool (Problem 9 (`search_docs`)): how do you choose the snippet a search result shows, and the window a read returns?
Our document search and reading tools in [`cs329z_hw1/agent/doc_search.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/doc_search.py) and [`cs329z_hw1/agent/cardinal_tools.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/cardinal_tools.py) are designed around the structure of the 24 Markdown files in `data/docs/` (273 `## ` sections total; longest section is 544 tokens, median is ~115 tokens, and all 24 files include an explicit `Effective:` / `Posted:` / `Updated:` / `Date:` line in their header preamble) and the two live constraints ($\ge 15/20$ accuracy across `[direct]`, `[deep]`, `[superseded]`, and `[lexical]` questions; $\le 6,000$ total `search_docs` + `read_doc` result tokens per conversation):

1. **Contextual Section Indexing & Ranking (`build_doc_index` & `search_docs_index`):**
   - Each document is split along Markdown `## ` section boundaries into `DocChunk` records that preserve exact 1-based line coordinates (`start_line..end_line`), the section heading, and the document's extracted header date (`_extract_date_info(lines)`). Any section exceeding `450` tokens is sub-chunked into $\le 350$-token windows along line boundaries.
   - Following Lecture 3's **Contextual Chunking** pattern, `_contextual_chunk_text(chunk)` concatenates the document's `# Title`, the section's `## Heading` (when sub-chunked), and the section's raw text into a single BM25 index (`chunk_bm25`) over the 273 chunks, so sections inside a document whose title matches query terms (e.g., `"GridLens"` in `# GridLens Architecture Overview` for Section `## 5. Recovery targets`) match naturally without needing a second index.
   - To prevent a long multi-section document like `employee-handbook` from monopolizing all $k=5$ slots and crowding out short superseding announcements (e.g., `engineering-announcement-2026-02-oncall-stipend` or `people-announcement-2025-11-pto-carryover`), we cap primary results at `MAX_CHUNKS_PER_DOC = 2` chunks per document, backfilling from deferred chunks only if fewer than $k$ total chunks matched across the corpus.

2. **How a Search Result Snippet Is Chosen (`_extract_snippet_from_chunk`, budget `SNIPPET_TARGET_TOKENS = 148` $\le 150$):**
   - **Whole-section fast path:** Because the median `## ` section in `data/docs/` is ~115 tokens, if a matched chunk's `raw_text` is $\le 148$ tokens (`count_tokens`), we return the entire section verbatim (`chunk.start_line..chunk.end_line`).
   - **IDF-weighted anchor line + outward expansion for longer sections:** When a section exceeds `148` tokens, we score every line in the chunk by the sum of corpus BM25 IDF weights of distinct query tokens appearing on that line (`sum(idf_map[t] for t in set(tokenize(line)) & query_terms)`). Starting at the highest-scoring anchor line `best_idx`, we preserve the chunk's `## ` heading line (`sec_lines[0]`) if it fits within `148` tokens alongside `best_line`, and then greedily expand `hi + 1` (forward) and `lo - 1` (backward) one complete line at a time while `count_tokens(candidate) <= 148`. Because snippets are assembled from verbatim document lines, they are guaranteed to share $\ge 4$ consecutive tokens with the document (`SNIPPET_SHARED_RUN = 4`).
   - **Metadata & Partial-Section Truncation Signals in `search_docs` Tool Output:** Each formatted result displays `doc_id`, `title`, the extracted header date (`Effective: YYYY-MM-DD` / `Posted: YYYY-MM-DD`), and exact 1-based line coordinates (`lines start_line..end_line of total_lines`), paired with a universal temporal-precedence rule (*when two documents, memos, or announcements cover the same topic and disagree, the one with the later effective/posted date supersedes the earlier one*). Crucially, whenever a snippet is smaller than its matched section (`start_line > section_start_line` or `end_line < section_end_line`), `search_docs` appends an explicit truncation notice: `[Section truncated: snippet shows only lines X..Y of section lines A..B. Call read_doc(doc_id=..., start_line=A) to read the full section.]`. Adding this truncation notice resolved our only two misses on the live evaluation (`d11`, where GridLens's 4-hour RTO was on line 61 just below the 15-minute RPO on line 59 of `architecture-overview`, and `d16`, where the `$500` primary stipend table was on lines 9–12 above the matched paragraph on lines 14–16 of `engineering-announcement-2026-02-oncall-stipend`), raising live accuracy from **18/20 (90%)** to **20/20 (100%)**.
   - **Empty-Result Guidance:** When `run_search_docs` returns `[]` (e.g., on zero-overlap `[lexical]` queries like `"payday"` or `"gym membership"`), `search_docs` returns a general hint reminding the model that BM25 requires exact word overlap, advising it to retry with synonyms or broader policy terms, and listing `idx.doc_ids` so the model can also inspect a relevant document directly via `read_doc`.

3. **How a `read_doc` Window Is Chosen (`read_doc_window`, budget `WINDOW_TARGET_TOKENS = 1000` $\le 1500$):**
   - Given `doc_id` and 1-based `start_line` (validated against `1..total_lines`, raising `LookupError` for unknown `doc_id` and `ValueError` for out-of-range `start_line`), `read_doc_window` starts with line `start_line` (`start_idx = start_line - 1`, `end_idx = start_idx + 1`) and greedily appends complete lines (`end_idx += 1`) while `count_tokens("\n".join(lines[start_idx : end_idx + 1])) <= 1000`.
   - Returning complete lines joined by `"\n"` with no added line numbers satisfies the exact contiguous-slice contract (`window["text"] == "\n".join(lines[start_line - 1 : end_line])`), guarantees that consecutive reads from `end_line + 1` cover the entire document without gaps or overlaps, stays safely under the 1,500-token per-window hard limit, and allows an agent to perform 1–2 `search_docs` calls (~800 tokens each) plus 3–4 `read_doc` calls (~1,000 tokens each) while staying well under the 6,000-token per-conversation budget (our live run averaged **1,158 result tokens** with a max of **1,963 tokens** across all 20 questions).

### Q5. Your terminal observation policy (Problem 10 (`terminal`)): what does the model see when a command prints far more than fits?
*(To be completed when implementing Problem 10)*

### Q6. Your compaction policy (Problem 11 (`compaction`)): how does it work? What goes first, and what do you never let go of?
*(To be completed when implementing Problem 11)*

### Q7. Your memory policy (Problem 12 (`memory`)): check the memory stores after the evaluation run (`uv run python -m cs329z_hw1.show memory` prints them). What is there? Does it make sense to store as a memory? Is anything missing that would have been useful to remember?
*(To be completed when implementing Problem 12 & running Problem 15)*

### Q8. Your approval policy (Problem 13 (`interactive`)): which calls run without approval in `confirm` mode, and why is that safe?
*(To be completed when implementing Problem 13)*

### Q9. `sandbox.py`: on your machine, what does it stop a command from doing, and what could a command still do?
*(To be completed when implementing Problem 10 / reviewing `sandbox.py`)*

### Q10. What limitations do you see in your harness as a whole?
- **Unindexed Email Metadata (`from`, `to`, `date`) in BM25 Retrieval:** Because `data.email_text()` only concatenates `subject` and `body`, BM25 cannot match sender/recipient email addresses or domains (e.g., in Problem 4 `q17`, `em-11801` was sent from `ybalestrieri@tallowmereud.org` with subject `"comments on your draft"` and never mentioned `"Tallowmere County Utility District"` in its body) and cannot filter by date range without reading individual emails.
- *(Additional whole-harness limitations to be added as we build Part 2)*
