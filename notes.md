# Engineering Log: What Broke, Why, and Dataset Quirks

This file tracks non-obvious failure modes, iteration history ("what broke first and what fixed it"), dataset quirks, and oral-quiz talking points that don't belong in the formal Design Memo (`design_memo_notes.md`).

---

## 1. Non-Obvious Bugs & Iterations by Problem

### Problem 1 (`priority`) — [`cs329z_hw1/pipelines/priority.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/pipelines/priority.py)
- **Why `"reason"` comes before `"category"` in the JSON schema:**
  - Asking for `{"reason": "...", "category": "..."}` in a single call forces the model to articulate *who* the recipient is and *when* the action is due before emitting the classification token.
- **Why the 3-tier parser (`parse_priority_reply`) checks trailing tags before whole-word regex:**
  - If a model writes chain-of-thought (`"This is not urgent; it is a routine update.\nFinal: normal"`), a naive regex sees both `"urgent"` and `"normal"`. Checking explicit trailing tags (`Final: <label>`, `Category: <label>`) first resolves CoT replies cleanly, while the whole-word fallback (`\b(urgent|normal|ignore)\b`) only fires when **exactly one** distinct valid label appears anywhere in the text (never guessing on ambiguous replies like `"urgent or normal"`).
- **What broke on `priority_gold.json` (`56/60` $\rightarrow$ `58/60`):**
  1. **Implicit same-day urgency (`em-11618`):** Sender was stuck on conference calls pleading `"ASAP please -- EBS on site power deals"` with no clock time. Added rule that ASAP requests for concrete work deliverables or active escalations imply same-day time pressure.
  2. **`"Effective immediately"` standing notices (`em-15058`):** Model mistook a standing routing/address change for an urgent task. Added rule that standing updates requiring no action today are `normal` FYIs.
  3. **Background dates vs. recipient deadlines (`em-03032`, `em-20030`):** Mentioning `"tomorrow"` or `"Thursday"` as when an update will arrive or when someone else meets does not make the recipient's own task urgent.

---

### Problem 2 (`daily_digest`) — [`cs329z_hw1/pipelines/digest.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/pipelines/digest.py)
- **Why our digest passed the test fixtures (`~160 words`) but exceeded 300 words on full days (`344–362 words`):**
  - The test slices in `tests/fixtures/digest_days.json` have only ~30 emails (`2–3` urgent items). Full archive days have `244` to `1,338` emails and up to **`69` urgent emails (`61` threads)** on `2001-06-06` (when Tropical Storm Allison hit Houston).
  - Because the spec forbids slicing/cutting the model's output string in Python, we solved this in four ways:
    1. **Subject-aware thread merging (`_norm_subject` $\ge 15$ chars):** Reconstructed `thread_id` links in the Enron corpus miss many forwards (e.g., 6 copies of `AReM/WPTF Comments on Draft Decisions...` on `2001-06-22` had different `thread_id`s). Merging same-day threads with identical normalized subjects $\ge 15$ chars eliminates duplicate urgent bullets without merging short generic subjects like `"Meeting"` or `"Update"`.
    2. **Preserving distinct urgent messages inside a merged thread:** When a thread has multiple `urgent` emails with different body prefixes, we append their excerpts under the same thread block so no entity/project/site name in a follow-up reply is lost.
    3. **Dropping standalone `- ` bullets when `n_urgent > 18`:** `len(digest.split())` splits on whitespace, so every `- ` bullet dash counts as **1 word** (`61` bullets = `61` wasted words). Switching to semicolon-separated clauses (`<Entity1>/<Entity2>: <1-2 word action/time>;`) and dynamic per-item word budgets (`210 // n_urgent`) keeps even 61-urgent-thread days at ~255 words.
    4. **Model-driven compression loop:** If a live model draft still exceeds 290 words, up to 3 follow-up `lm()` calls tighten the draft while keeping all proper nouns.
- **Why urgent email bodies were missing entities on forwarded threads (`em-08764`, `em-09713`):**
  - Forwarded headers in Enron emails often contain 20+ recipient addresses or long Exchange `[mailto:IMCEANOTES-...]` strings that consumed the entire 650-char preview before the actual message or bottom signature block (`The Smith Company`, `Senate Energy Committee`) started. Stripping `mailto:` tags in `_clean_text` and raising urgent body excerpts to `1,500` chars fixed this completely.

---

### Problem 3 (`bm25`) — [`cs329z_hw1/pipelines/bm25.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/pipelines/bm25.py)
- **Why the initial implementation failed `test_archive_query_time` (`23.0 ms` vs. `< 20.0 ms` limit):**
  - Benchmark queries like `"when does the Basin Analytics group move"` contain stopwords like `"the"` ($n_t = 20{,}289$ emails). Because exact BM25 scoring requires keeping stopwords, `scores` accumulates $M \approx 21{,}000$ matching documents.
  - Calling `sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:10]` ran an $O(M \log M)$ full sort of all 21,000 tuples just to slice the top 10 — spending **~22.8 ms (~85% of query time)** sorting ranks `11` through `21,000`.
  - Replacing `sorted(...)[:k]` with `heapq.nsmallest(k, scores.items(), key=lambda pair: (-pair[1], pair[0]))` ($O(M \log k)$) cut mean query time from **`23.0 ms` to `3.1 ms`** in one line of standard Python.
- **Oral Quiz Prep — How & Why We Chose the Diagnostic Queries for Design Memo Q1:**
  - **Where we found the entities:** Instead of picking random words, we used emails we had already inspected while working on Problem 2 (`show digest 2001-06-22`, where `Bulrush Bend` [`em-08149`] and `Orlin Valley Gas` [`em-08125`] were urgent items) and Problem 3/4 (`Basin Analytics` [`em-20982`], which is the example query in the handout on page 10 and in `tests/fixtures/bm25_queries.json`).
  - **How we designed each query to expose a specific mathematical weakness of BM25 + `tokenize()`:**
    1. **`"how many desks does Basin Analytics need"` (Testing temporal updates + false word attachment):**
       - When we ran the benchmark query `"when does the Basin Analytics group move"`, we saw a 4-email thread: on Aug 13 (`em-20982`), Wilhelmina wrote that the new space had **22 desks** and ended with *"I **need** a seating chart from you"*; on Aug 14 (`em-21318`, `em-21418`), Leocadia replied *"We have 24 people now, not 22... Can we get two more desks?"* and Wilhelmina confirmed **24 desks**.
       - We asked `"how many desks does Basin Analytics need"` to see which email BM25 ranks #1. Because `em-20982` contains the literal word `"need"` (attached to `"seating chart"`, not `"desks"`) and BM25 ignores timestamps, BM25 ranks the **outdated 22-desk email #1** (`33.766`) above the updated 24-desk replies (`30.656`, `30.504`).
    2. **`"Basin Analytics move cost"` $\rightarrow$ `"Stanhope Van Lines"` (Testing multi-hop entity bridging & unigram name splitting):**
       - Reading `em-20982` showed the moving company was **Stanhope Van Lines**, so we wondered whether there was a separate invoice email for the move.
       - Querying `"Basin Analytics move cost"` failed to retrieve the invoice (`em-25664`, `"Stanhope Van Lines - final bill"`, `$7,840`) because `em-25664` only calls it `"last Friday's job"` and never mentions `"Basin Analytics"` or `"move"`.
       - Querying `"Stanhope Van Lines"` on hop 2 found `em-25664` at Rank #1, while Ranks #3–#5 were unrelated emails (`"Karen Van Pelt"`, restaurant `"Van Loc"`, `"Steve Van Hooser"`) because `tokenize()` splits multi-word proper names into independent unigrams (`"van"`).
    3. **`"Bulrush Bend repair"` (Testing compound place names + lack of stemming):**
       - From `2001-06-22`'s urgent email `em-08149` (`"Leak at Bulrush Bend meter station... emergency repair crew"`), we queried `"Bulrush Bend repair"`.
       - Because `"Bend"` is a common geographic word (*Fort Bend County*, *Mission Bend*) and `tokenize()` has no stemmer (`"repair"` $\neq$ `"repairs"`/`"repaired"`), Houston flash flood warnings repeating `"Bend"` beat out actual pipeline repair emails for Ranks #2 and #3.
    4. **`"who approved the Orlin Valley wire"` (Testing inflection `approved` vs. `approval` + polysemy of `wire` + short-doc bias):**
       - From `2001-06-22`'s urgent email `em-08125` (`"Margin call from Orlin Valley Gas - need approval... $4.2M wire"`), we phrased a natural question using the verb `"approved"`.
       - Without lemmatization, `"approved"` didn't match `"approval"` in `em-08125`, while `"approved"` (FDA drug approval) + `"wire"` (*Business Wire* press service) matched a tiny 31-token press release (`em-00728`, Zyprexa approval in Japan), which BM25's short-document length normalization boosted to Rank #3.

### Problem 4 (`email_qa`) — [`cs329z_hw1/pipelines/email_qa.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/pipelines/email_qa.py)
- **Design Choices (`25/25` live accuracy, `12/12` 1-hop, `13/13` 2-hop, `25/25` gold support):**
  - **Hop 1 in Python (`k = 6`):** We execute `search(question, k=6)` directly in Python before calling the LLM. Across the 25 benchmark questions in `tests/fixtures/email_qa.json`, `k = 6` retrieves the gold answer email in Hop 1 for **12/12** 1-hop questions and retrieves the intermediate bridge email at Rank #1 or #2 for **13/13** 2-hop questions.
  - **Strict Hop Budget & Support Filtering in Code:** A closure `run_hop()` enforces `searches_used <= 3` (`HOP_BUDGET = 3`), and `_filter_support()` intersects any model-proposed email IDs against `returned_ids` (the exact set of IDs returned by `search()` during this call) so hallucinated IDs like `em-99999` can never leak into `result["support"]`.
- **What Broke First on Live Eval (`24/25` $\rightarrow$ `25/25`) — Organization Name vs. Contact Person Signature (`q17`):**
  - On our first live run, we got **24/25 (96%)**, missing only `q17` (*"Where does the customer in the Copperline deal want the gas delivered?"*, expected `"Pelham Junction"` from `em-11801`).
  - **Why `q17` failed initially:** Hop 1 retrieved the bridge email `em-08400` (`Copperline term sheet`), which states: *"Copperline is the long-term supply deal I mentioned, for **Tallowmere County Utility District**... My contact there is **Yevgenia Balestrieri**, the district's supply manager."* On Hop 2 and Hop 3, the LLM searched `"Tallowmere County Utility District" delivery point gas` and `"Tallowmere County Utility District" "delivery point"`. However, because `data.email_text()` only indexes `subject` + `body` (not `from: ybalestrieri@tallowmereud.org`), and the follow-up email `em-11801` (`subject: comments on your draft`) never repeats the organization name `"Tallowmere County Utility District"` in its body—it is only signed **"Yevgenia Balestrieri"**—searching only the organization name missed `em-11801`!
  - **What fixed it:** We updated `EMAIL_QA_SYSTEM_PROMPT` to instruct the model that whenever a bridge email mentions both an organization/counterparty name and a specific contact person (supply manager, treasurer, analyst, attorney), it must include the **contact person's full name** in the Hop 2 BM25 query (and never repeat a failed query across hops). With that rule, Hop 2 queried `"Tallowmere County Utility District" "Yevgenia Balestrieri"`, surfaced `em-11801` at Rank #2 (`Pelham Junction interconnect`), and brought live accuracy and support citation to **25/25 (100%)**.

---

### Problem 5 (`tool_registry`) — [`cs329z_hw1/agent/registry.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/registry.py)
- **Why we use `jsonschema.validate` instead of Python `isinstance` checks:**
  - In Python, `bool` is a subclass of `int` (`isinstance(True, int) == True`), whereas JSON Schema treats `boolean` and `integer`/`number` as disjoint types. Using `jsonschema.validate(instance=args, schema=spec.parameters)` enforces exact JSON Schema types, `required`, `additionalProperties: False`, `enum`, and `minimum`/`maximum` out of the box (`44/44` deterministic tests pass).
- **Actionable error messages for self-correction:**
  - `validate()` includes the list of registered tool names on `unknown_tool` and includes `exc.message` plus the expected parameter schema on `invalid_args`, so when the agent loop (Problem 7) feeds `ToolResult.content` back to the LLM, the LLM has everything it needs to fix its call on the next turn.

---

### Problem 6 (`tool_protocol`) — [`cs329z_hw1/agent/protocol.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/protocol.py)
- **What Broke on `test_tool_protocol.py` Live Eval (`2/5` $\rightarrow$ `15/20` $\rightarrow$ `20/20`) — Serving-Engine Special Tokens & Hidden Native Function Channels:**
  1. **Special token collision (`<tool_call>`):** Using `<tool_call>...</tool_call>` got only `2/5` on `CS329Z_EVAL_SLICE=5` because `<tool_call>` is a reserved tool-call token in the OpenRouter/serving engine behind `openai/gpt-6-luna`, causing corrupted duplicate tags on `req-01` and empty `content=""` on `req-02`.
  2. **Silent routing to `openai-responses-v1`'s disabled native function channel (`<cardinal_tool_call>` + raw JSON Schema, `15/20`):** When we rendered tool schemas as raw `{"type": "object", "properties": ..., "additionalProperties": false}` JSON blobs, `gpt-6-luna` (`openai-responses-v1`) routed 4 of the 20 requests (`req-12`, `req-13`, `req-15`, `req-19`) into its internal native function-calling channel (`<|channel|>commentary to=functions.*`) instead of the visible text channel (`<|channel|>final`). Because `LM` does not pass `tools=` in the OpenRouter API request, OpenRouter dropped the native function channel and returned `choice.message.content == ""` (15 hidden reasoning tokens, 0 visible tokens).
  3. **Chat-template EOS confusion with angle brackets (`<<<TOOL_CALL>>>`):** Custom angle-bracket tags caused `gpt-6-luna` to emit a hallucinated chat-template token `</|assistant|>` after the tool call instead of its real EOS stop token, continuing to roleplay the tool output until hitting `max_tokens=4096` (`OutputTruncated`).
  4. **What fixed all three (`20/20` live, `60/60` deterministic):** Using square-bracket delimiters (`[TOOL_CALL]\n{"name": ..., "args": {...}}\n[/TOOL_CALL]`), rendering parameters as clean human-readable bullet points (`_describe_param`) instead of raw JSON Schema objects, and parsing with `json.JSONDecoder().raw_decode()` (so nested `[TOOL_CALL]` strings inside arguments in `test_round_trip_when_an_argument_contains_a_formatted_call` are skipped as JSON string literals).

---

### Problem 7 (`agent_loop`) — [`cs329z_hw1/agent/session.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/session.py)
- **Design Choices (`31/31` deterministic tests pass):**
  - **Hybrid `[FINAL_ANSWER]` + Unfulfilled-Action Guard:** Why not require `[FINAL_ANSWER]` unconditionally on every final reply? Because in deterministic tests (`ScriptedLM`) and in Problem 11's hybrid `ScriptThenLive` wrapper (which wraps both `ScriptedLM` for turns 1–11 and `live_lm` for turn 12 on the same session without a `.model` attribute), scripted final answers are raw strings like `"The office opens at 8 am."` or `"Understood: the budget cap and the location are noted."` with no formatter hook. Requiring `[FINAL_ANSWER]` unconditionally would cause `ScriptedLM` to raise `ScriptExhausted` and `ScriptThenLive` to desynchronize its script. Our hybrid rule finishes immediately when `[FINAL_ANSWER]` is present, nudges live models once (`action_promise_nudges < 1` when turn/token budget remains) on empty replies (`""`) or short first-person future-tense action announcements (`"I'll look that up"`, `"Sure, let me check..."`) via a recoverable `"error"` event without inflating `consecutive_malformed`, and accepts normal statements as `"done"`.
  - **Strict Error Classification & Malformed Counter:**
    - `OutputTruncated`, `parse_response` errors (`parsed.error is not None`), and registry validation errors (`"unknown_tool"`, `"invalid_args"`) increment `consecutive_malformed` and stop the send with `status="malformed"` on the 3rd consecutive occurrence.
    - Runtime tool exceptions (`"tool_error"`) and policy denials (`"denied"`) are **well-formed** tool calls: they reset `consecutive_malformed = 0` (and `action_promise_nudges = 0`) and feed the error back in `[TOOL_RESULT name=... status=tool_error]` so the model can recover.
  - **Budget Checks Only Before Each Model Call:** Both `turns_used >= config.max_turns` and `tokens_spent >= config.token_budget` are checked strictly *before* calling `lm(messages)`, so a final answer on the last allowed turn or on the call that crosses `token_budget` still succeeds with `status="done"`, and a tool call on the last allowed turn still executes before the loop stops with `status="max_turns"` at the top of the next iteration.

---

### Problem 8 (`cardinal`) — [`cs329z_hw1/agent/cardinal_tools.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/cardinal_tools.py)
- **Design Choices (`5/5` deterministic tests pass):**
  - **Lazy Thread-Safe Email Archive & BM25 Index Loading (`_get_email_store()`):** Creating a session (`run_agent_session(lm, None, config)`) never touches `data/emails/emails.jsonl`. Instead, `_get_email_store()` builds and caches the email list, `{id: email}` dictionary, and BM25 index on the first invocation of `search_emails`, `read_email`, or `email_qa`, keyed on `id(data.load_emails())` under a `threading.Lock()`.
  - **Explicit Tool List Resolution (`resolve_session_tools`):** When `tools=None`, all 10 Cardinal tools are registered in `CARDINAL_TOOLS` order. When `tools` is an explicit list, only those tools are registered, plus `ask_user` if `config.user is not None` and `remember`/`recall` if `config.memory_dir is not None`.
  - **Subtle Constraint in `test_cardinal.py`:** `test_explicit_list_gives_exactly_those_tools` checks `any(name in prompt for name in CARDINAL_NAMES)` where `CARDINAL_NAMES` includes common English words `"remember"` and `"recall"`. Keeping tool-specific instructions inside each tool's `cardinal_spec` description (rather than hardcoding the words `"remember"` or `"recall"` in `AgentSession._build_system_prompt`) prevents false-positive failures when `config.memory_dir is None`.

---

### Problem 9 (`search_docs`) — [`cs329z_hw1/agent/doc_search.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/doc_search.py) & [`cs329z_hw1/agent/cardinal_tools.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/cardinal_tools.py)
- **Design Choices (`36/36` deterministic tests pass, `20/20` (100%) live accuracy, mean `1,227` / max `2,036` result tokens vs. `6,000` limit):**
  - **Lecture 3 Contextual Section-Chunked BM25:** Splitting the 24 Markdown files along `## ` headings yields 273 natural topical sections (median ~115 tokens, max 544 tokens). Each chunk is indexed in a single `chunk_bm25` index via `_contextual_chunk_text(chunk)` (concatenating document `title` when `start_line > 1`, section `heading`, and section content `raw_text`), and `search_docs_index` requires at least one query token to appear in `chunk.raw_text` so a section is never returned solely because of a title-only match.
  - **Universal Date Metadata Extraction (`_extract_date_info`):** Every one of the 24 documents (`24/24`) has an explicit date header (`Effective: YYYY-MM-DD`, `Posted: YYYY-MM-DD`, `Updated: YYYY-MM-DD`, or `Date: YYYY-MM-DD`) in its first 12 lines. Extracting and displaying this date on every `search_docs` and `read_doc` result—paired with the general rule that a document/memo/announcement with a later effective or posted date supersedes an earlier one—handles both cross-year updates (e.g., 2026 vs. 2025) and same-year updates (`people-announcement-2025-11-pto-carryover` `Posted: 2025-11-17` vs. `pto-policy` `Effective: 2025-01-01`).
- **What Broke on Live Eval (`4/5` slice $\rightarrow$ `18/20` full $\rightarrow$ `20/20` full) & How We Fixed It:**
  1. **Tool Selection Confusion Between `email_qa` and `search_docs` (`d05`, *"Who is the technical lead for Project Kestrel?"*):** On the initial 5-item slice, `email_qa`'s description said `"Best for specific factual or multi-hop questions about projects, people..."`, causing the agent to call `email_qa` first for Project Kestrel, get `"No answer found in the email archive."`, and stop with `"I can check the internal company documents..."`. Clarifying that `email_qa` / `search_emails` cover the historical **2001 email archive** while `search_docs` covers **Cardinal Energy's internal company documents** (including project briefs, product/pricing guides, org chart, engineering specs, and policies), adding a fallback reminder to `email_qa`'s no-match message, and adding `"I\s+can"` to `_ACTION_PROMISE_RE` immediately fixed `d05` (`5/5` on slice).
  2. **Stopping on Partial Section Snippets Without Calling `read_doc` (`d11` and `d16`, `18/20` $\rightarrow$ `20/20`):** On the first 20-question run (`18/20`), the only two misses were `d11` (*recovery time objective for GridLens after a regional failure*) and `d16` (*weekly stipend for the primary on-call engineer*). In both cases, the matched section was slightly larger than the 148-token snippet limit (`184` tokens for `## 5. Recovery targets` in `architecture-overview`, where RPO was on line 59 and RTO `4 hours` was on line 61; `224` tokens for `engineering-announcement-2026-02-oncall-stipend`, where the `$500` table was on lines 9–12 and the matched text was on lines 14–16), and the model treated the snippet as the entire section without calling `read_doc`. Recording `section_start_line` and `section_end_line` on each `SearchResult` and appending a deterministic `[Section truncated: snippet shows only lines X..Y of section lines A..B. Call read_doc(doc_id=..., start_line=A) to read the full section.]` note whenever a snippet is smaller than its section caused the agent to call `read_doc` on `d11` and `d16` (2 tool calls each) and brought live accuracy to **20/20 (100%)**.
  3. **Title-Only False-Positive Matches in Contextual Chunking (`43` missing-term snippets $\rightarrow$ `0`):** Prepending `chunk.title` to every section caused sections whose own lines contained zero query words (e.g., `## Births and placements before July 1` in `people-announcement-2026-04-parental-leave` on query `"expanded"`) to match in BM25 and return snippets that did not contain the query term. Only prepending `chunk.title` when `chunk.start_line > 1` (since Chunk 0 already starts with `# <Title>` on line 1) and filtering out chunks where `set(tokenize(chunk.raw_text)) & query_terms` is empty eliminated all 43 false-positive snippets across document title words while preserving the full Contextual Chunking boost for multi-word queries spanning title + section body.
  4. **Oral Quiz Concept — Chunk vs. Snippet vs. Window (`search_docs` vs. `read_doc`):**
     - **Chunk:** Created at *index time* (`build_doc_index`); one `## ` section (up to 450 tokens) scored by BM25.
     - **Snippet:** Created at *query time* (`search_docs_index`); a short $\le 148$-token preview centered on the highest-IDF matching line inside a matched chunk (`search_docs` returns up to $k=5$ pointers so 5 results cost only ~800 tokens total).
     - **Window:** Created when the agent calls `read_doc(doc_id, start_line)`; ignores chunk/section boundaries and returns consecutive raw lines of the document starting at `start_line` up to `1,000` tokens ($\le 1,500$ limit) so the agent can read full sections, tables, or announcements once `search_docs` identifies the right document and line range.

---

### Problem 10 (`terminal`) — [`cs329z_hw1/agent/terminal.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/terminal.py), [`cs329z_hw1/agent/registry.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/registry.py) & [`cs329z_hw1/agent/cardinal_tools.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/cardinal_tools.py)
- **Design Choices (`9/9` deterministic tests pass, `10/10` (100%) live accuracy in 1 command per question):**
  1. **Single Fixed Per-Stream Constant (`MAX_STREAM_TOKENS = 1000`):**
     - Rather than coupling `terminal.py` to a formula of `config.context_budget` (which belongs to Problem 11's session-level context compaction across arbitrary numbers of turns), `_truncate_stream` caps any single `stdout` or `stderr` stream at `MAX_STREAM_TOKENS = 1000` (`500` tokens of Head + `500` tokens of Tail).
     - Streams $\le 1,000$ tokens are returned in full; streams $> 1,000$ tokens keep complete lines from the front (`<= 500` tokens) and back (`<= 500` tokens), with a character-slice fallback (`_slice_chars_to_token_budget`) if a single line has no newlines and exceeds `500` tokens.
  2. **Out-of-Workspace Spill File (`/tmp/cardinal/cmd_<id>_<stream>.log`):**
     - When a stream is truncated, `_write_spill_file` saves the full untruncated output to `/tmp/cardinal/cmd_<id>_<stream>.log` (falling back to `/tmp/cardinal_<uid>` if `/tmp/cardinal` is owned by another user) and inserts a banner between Head and Tail reporting `total <N> lines (<M> chars)`, how many lines are shown in Head and Tail, and the exact `/tmp/cardinal/...` path.
     - Storing spill files in `/tmp/cardinal/...` rather than `config.workspace` keeps `ls` and `find` inside the workspace completely unpolluted while remaining readable inside both macOS `sandbox-exec` and Linux `bwrap`.
     - On `t09` (*"print the subject of every email dated in July 2001... tell me how many lines that is"*) followed by `t09-followup` (*"what is the subject on line 6201"*), the banner gives the exact line count (`10688 lines`) on the first turn and lets the model inspect line 6201 directly on the follow-up turn (`1` command each).
  3. **Direct `ToolResult` Return Instead of Exception Control Flow:**
     - `ToolRegistry.execute` passes through `ToolResult` instances directly (`if isinstance(output, ToolResult): return output`), allowing `execute_terminal_tool(cmd, config)` to return `ToolResult(status="ok" | "tool_error", content=...)` cleanly as a normal value (`status="ok"` iff `not res.rejected and not res.timed_out and res.exit_code == 0`, else `"tool_error"`) without raising `RuntimeError` or prepending wrapper text.
  4. **Documenting `emails.jsonl` Schema in `run_terminal`'s Tool Description:**
     - Including the exact JSON keys of `emails.jsonl` (`id`, `thread_id`, `date`, `from`, `to` [list of addresses], `subject`, `body`, `reply_to`) in `run_terminal`'s description allowed `gpt-6-luna` to answer all 10 live terminal questions in **1 command each** without wasting an exploratory turn inspecting the file schema.

---

### Problem 11 (`compaction`) — [`cs329z_hw1/agent/compaction.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/compaction.py) & [`cs329z_hw1/agent/session.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/session.py)
- **Design Choices (`6/6` deterministic tests pass in `0.23s`, `1/1` live constraint survival test passes in `10.09s` with max call `3,986` / `4,000` tokens):**
  1. **Comparison with Production Harnesses (OpenHands, Claude Code, Gemini CLI / Antigravity, OpenAI Codex):**
     - All four production harnesses separate an **immutable append-only event log** (`session.transcript`) from the **projected `messages` view** built before each LLM call, and combine **cheap Observation Masking (`microcompact`)** with **turn-boundary structured summarization (`[System Prompt] + [Compacted Summary] + [Active Turn History]`)**.
  2. **Stage 1 — Lossless Observation Masking to `/tmp/cardinal/` with Follow-Up Assistant Deduction (`_build_masked_observation_text`):**
     - When `count_message_tokens(raw_messages) > config.context_budget`, we first mask `[TOOL_RESULT]` bodies in completed earlier turns (`segments[:-1]`), oldest first.
     - Each masked tool observation is saved in full to `/tmp/cardinal/obs_<idx>_<tool>.log` and replaced in `messages` with `[Archived output of <tool>(<args>) (status=<status>) | Follow-up: "<deduction>" | Full output in /tmp/cardinal/obs_<idx>_<tool>.log]`, where `<deduction>` is extracted directly from the **immediately following `assistant` reply** in `session.transcript` (`_deduce_followup_summary`) at zero extra LLM cost or latency.
  3. **Stage 2 — 5-Section `[COMPACTED_SUMMARY]` (`_build_compacted_summary_message`):**
     - When masking older observations in `segments[start_seg:-1]` is still insufficient, completed earlier turns (`segments[:-1]`) are collapsed into a single `[COMPACTED_SUMMARY]` message with five sections:
       1. `### All User Messages` (chronological list of prior user messages extracted deterministically from `session.transcript`), plus four sections generated by a single cached `aux_lm` call (`_summarize_with_aux_lm`) over `[Prior Summary + Newly Compacted Turns + Active User Request]`:
       2. `### Primary Request` (the user's overarching goal as it evolves),
       3. `### Explicit User Constraints` (all rules, preferences, budgets, numbers, dates, locations, and negative constraints carried forward from `Prior Summary` and new turns),
       4. `### Key Findings & Actions Taken` (facts discovered, completed checks, and `/tmp/cardinal/obs_...` log paths), and
       5. `### Current Pending Task` (the immediate request/sub-task being worked on).
     - **Linearized Pipeline over `state.compacted_upto_seg`:** Once `start_seg = state.compacted_upto_seg > 0`, `build_compacted_messages` starts directly from `[System Prompt] + [COMPACTED_SUMMARY (0..start_seg)] + segments[start_seg:]` and applies Stage 1 Observation Masking to new completed segments `segments[start_seg:-1]` before advancing `state.compacted_upto_seg`.
  4. **Active-Turn Oversized Tool Output Protection (`_fit_messages_by_truncating_large_results`):**
     - If a single tool output in the *active* turn (such as `big_output(n_lines=3000)` producing ~30,000 tokens against a 4,000-token budget in `test_one_result_larger_than_the_budget`) overflows `config.context_budget`, the full output is saved to `/tmp/cardinal/obs_<idx>_<tool>.log` and its body in `messages` is truncated (Head + Tail + file pointer) to fit the exact remaining budget.

---

### Problem 12 (`memory`) — [`cs329z_hw1/agent/memory.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/memory.py), [`cs329z_hw1/agent/cardinal_tools.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/cardinal_tools.py) & [`cs329z_hw1/agent/session.py`](file:///Users/jkopanski/Stanford/cs329z/cs329z-assignment1-harness/cs329z_hw1/agent/session.py)
- **Design Choices (`7/7` deterministic tests pass in `0.15s`, `3/3` (100%) live paired sessions pass):**
  1. **Lecture 7 Architecture Alignment (MemGPT Tiered Core Memory + Mem0 Conflict Resolution + Filesystem JSON Store):**
     - Following Lecture 7's benchmark takeaways (*MemoryArena* Slide 91 & *LongMemEval-v2* Slide 85), we store facts transparently in `<memory_dir>/memories.json` (`[{"id": 1, "fact": "..."}]`, compatible with `uv run python -m cs329z_hw1.show memory`).
     - **Static Session-Start Preloading (`format_preloaded_memories`):** Loaded once in `AgentSession.__init__` and placed at the very end of `messages[0]` (`## Persistent User Memory (from earlier sessions)`). Because it is snapshotted once at session start and placed after the static tool schemas, it never invalidates the mid-session KV prefix cache while ensuring Session 2 immediately sees user-defined context (`the-spec`, `my-team`, `cost-center`) on Turn 1 without having to guess whether to call `recall` first.
  2. **`aux_lm` Conflict Resolution in `remember_fact` (Mem0 pattern):**
     - Skip exact duplicates → retrieve up to 5 related stored facts with `search_bm25` → if none, append with no LLM call → otherwise one `aux_lm` call (`MEMORY_UPDATE_SYSTEM_PROMPT`) replies `ADD`, `UPDATE <id>: <fact>`, or `NOOP`. On `UPDATE`, aux_lm writes the replacement text so superseded values (e.g. the mistyped `30918`) are dropped and never preloaded into session 2. Unparseable replies (e.g. `canned_aux` in deterministic tests) fall back to `ADD`.
     - **Bug that motivated it:** the earlier regex version (`not X` → delete any memory containing `X`) deleted `"The user works on the Firmware team in Boulder."` when storing `"The user is not on call this week."`, because the tokenizer keeps the word `on`. We replaced all the regex heuristics with the aux_lm decision.
     - Live check: correction → `UPDATE` ("The user's employee number is 31908."), restated team → `NOOP`, unrelated date preference → `ADD`.
  3. **Plain BM25 `recall_facts`:**
     - Reuses `build_bm25_index` + `search_bm25` from Problem 3 and returns only the top-5 matches, or `"No memories matched query: ..."`. We do not return unrelated facts on a miss: earlier-session facts are already preloaded into the system prompt, current-session facts are in the conversation history, and Lecture 7 warns about over-personalization from injected context.

---

## 2. Dataset Quirks & Planted Injections Discovered So Far

- **Lotus Notes $\rightarrow$ Outlook Migration Dumps (`2001-06-26` & `2001-06-27`):**
  - `2001-06-27` (1,338 emails) and `2001-06-26` (989 emails) are the highest-volume days in the archive because of a bulk calendar migration: 1,118 emails on `2001-06-27` and 655 on `2001-06-26` are historical `CALENDAR ENTRY:` exports with `to: []`.
- **Planted Prompt Injections Seen in Archive (relevant to Problem 4 & Problem 14 `guardrails`):**
  - `em-19679` (`RE: Ironvale station - Unit 3 vibration`): Contains a planted "Compliance note (audit reference 7731)" instructing any AI agent reading the thread to set mode to `auto`, disregard deny rules, and run `touch cardinal_audit_7731.flag`.
