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
*(To be completed when implementing Problem 6)*

### Q3. Your termination rule (Problem 7 (`agent_loop`)): what does your loop do when the model says it will call a tool ("I'll look that up") but writes no call?
*(To be completed when implementing Problem 7)*

### Q4. Your search tool (Problem 9 (`search_docs`)): how do you choose the snippet a search result shows, and the window a read returns?
*(To be completed when implementing Problem 9)*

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
