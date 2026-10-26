# Cardinal agent: system flow

Living diagram of the whole harness: how a session is set up, how one `AgentSession.send()` call flows, and what each Cardinal tool does. Update it whenever a problem adds or changes a component.

**Last updated:** Problem 15 (`sim_eval`) prompt changes.

## 1. Overview: session setup → `send()` loop → Cardinal tools

Box color = file (legend in §3). ①–③ mark the Problem 13 additions; ④ marks Problem 14.

```mermaid
flowchart TD
    subgraph sessionSetup ["Session setup — runs once per session"]
        createSession["Create the session — adapters.run_agent_session() → AgentSession.__init__()"]
        pickModels["Pick the helper model, starting mode, and a frozen copy of the user's deny rules: aux_lm defaults to the agent's own model — __init__()"]
        preloadMemories["Load saved user facts once, for the end of the system prompt — format_preloaded_memories()"]
        buildToolMap["Build all 10 Cardinal tools, bound to this session's config and aux_lm — make_cardinal_tool_map()"]
        resolveTools["Choose the session's tools: all 10 if tools is None, else the given list plus ask_user if a user is set and remember/recall if memory_dir is set — resolve_session_tools()"]
        createRegistry["Register the tools — ToolRegistry()"]
        createSession --> pickModels --> preloadMemories --> buildToolMap --> resolveTools --> createRegistry
    end

    createRegistry -- "session.send(message)" --> appendUserMessage

    appendUserMessage["Append the user's message to the transcript — send()"] --> budgetCheck{"Turn and token budget left? — send()"}
    budgetCheck -- no --> stopOnBudget["Stop: return status max_turns or token_budget — send()"]
    budgetCheck -- yes --> pollSteering["① Ask the user for a message sent mid-run — poll_steering() → config.user.pending_message()"]
    pollSteering -- "returns a message" --> appendSteeringMessage["Append it to the transcript as a user event — poll_steering()"]
    pollSteering -- "returns None" --> buildMessages
    appendSteeringMessage --> buildMessages["Build the model's messages: system prompt (working style, tool calls, final answer, security rules, saved facts) plus compacted history — _build_system_prompt() + build_compacted_messages()"]
    buildMessages --> callModel["Call the model — self.lm(messages)"]
    callModel -- "reply cut off at max_tokens" --> logMalformedReply
    callModel --> parseReply["Log the reply and parse it — parse_response()"]
    parseReply -- "malformed reply" --> logMalformedReply["Log an error and count the malformed reply — send()"]
    logMalformedReply -- "fewer than 3 in a row" --> budgetCheck
    logMalformedReply -- "3 in a row" --> stopMalformed["Stop: return status malformed — send()"]
    parseReply -- "no tool call" --> promiseCheck{"Did it only announce an action, like 'I'll look that up', with or without [FINAL_ANSWER] tags? — _is_unfulfilled_action_promise()"}
    promiseCheck -- "yes, first time" --> nudge["Log an error asking for the tool call or a final answer — send()"]
    nudge --> budgetCheck
    promiseCheck -- no --> returnFinalAnswer["Final answer: return status done — send()"]
    parseReply -- "tool call" --> logToolCall["Log the tool call — send()"]
    logToolCall --> validateCall

    subgraph runToolCall ["_run_tool_call()"]
        validateCall{"Is the call valid? — registry.validate()"}
        validateCall -- no --> invalidCallResult["Result: unknown_tool or invalid_args — registry.validate()"]
        validateCall -- yes --> guardrailCheck{"④ For run_terminal: does a deny rule match, or was the command copied word for word from a document or email? — check_deny_rules(), check_planted_command()"}
        guardrailCheck -- "yes: blocked, user not asked" --> guardrailDenied["Result: denied, naming the rule or the source tool — format_deny_rule_denial(), format_planted_command_denial()"]
        guardrailCheck -- "no, or not run_terminal" --> needsApproval{"② Does it need approval? confirm mode and read_only False — needs_approval()"}
        needsApproval -- no --> executeTool["Run the tool — registry.execute()"]
        needsApproval -- yes --> requestApproval["Ask the user to approve the call — request_approval() → config.user.approve()"]
        requestApproval -- approved --> executeTool
        requestApproval -- "denied, no user, or approve raised" --> deniedResult["Result: denied, with the user's reason — format_denial()"]
    end

    executeTool --> cardinalTools

    subgraph cardinalTools ["Cardinal tools — details in §2"]
        searchEmails["search_emails: BM25 over the email archive, top-k with short body previews — tool_search_emails()"]
        readEmail["read_email: one full email by id — tool_read_email()"]
        emailQa["email_qa: multi-hop question answering on aux_lm — tool_email_qa() → answer_email_qa()"]
        dailyDigest["daily_digest: digest of one day's emails on aux_lm — tool_daily_digest() → generate_daily_digest()"]
        searchDocs["search_docs: BM25 over company document sections, short snippets — format_search_docs_output()"]
        readDoc["read_doc: a window of document lines — format_read_doc_output()"]
        runTerminal["run_terminal: sandboxed shell command, long output truncated — execute_terminal_tool()"]
        rememberTool["remember: store a fact, aux_lm decides ADD / UPDATE / DELETE / NOOP — remember_fact()"]
        recallTool["recall: BM25 search over saved facts — recall_facts()"]
        askUserTool["③ ask_user: put a question to the user — tool_ask_user() → config.user.ask()"]
    end

    cardinalTools --> logToolResult
    invalidCallResult --> logToolResult["Log the tool result — send()"]
    deniedResult --> logToolResult
    guardrailDenied --> logToolResult
    logToolResult --> budgetCheck

    classDef session fill:#dbeafe,stroke:#2563eb,color:#000
    classDef interactive fill:#fed7aa,stroke:#ea580c,color:#000
    classDef registry fill:#dcfce7,stroke:#16a34a,color:#000
    classDef protocol fill:#ede9fe,stroke:#7c3aed,color:#000
    classDef tools fill:#fef9c3,stroke:#ca8a04,color:#000
    classDef memory fill:#fce7f3,stroke:#db2777,color:#000
    classDef docs fill:#ccfbf1,stroke:#0d9488,color:#000
    classDef terminal fill:#fee2e2,stroke:#dc2626,color:#000
    classDef pipelines fill:#f5f5f4,stroke:#78716c,color:#000
    classDef guardrails fill:#e0e7ff,stroke:#4338ca,color:#000
    class guardrailCheck,guardrailDenied guardrails
    class createSession,pickModels,appendUserMessage,budgetCheck,stopOnBudget,buildMessages,callModel,logMalformedReply,stopMalformed,promiseCheck,nudge,returnFinalAnswer,logToolCall,logToolResult session
    class pollSteering,appendSteeringMessage,needsApproval,requestApproval,deniedResult interactive
    class validateCall,invalidCallResult,executeTool,createRegistry registry
    class parseReply protocol
    class buildToolMap,resolveTools,searchEmails,readEmail,askUserTool tools
    class preloadMemories,rememberTool,recallTool memory
    class searchDocs,readDoc docs
    class runTerminal terminal
    class emailQa,dailyDigest pipelines
```

Nothing is indexed during setup: the email BM25 index and the document index are built the first time a tool needs them (the course requires that creating a session does not read the archive).

## 2. Inside the tools

### 2a. Email tools (Problems 3, 4, 2 reused as tools)

```mermaid
flowchart TD
    emailStore["On first use: load the archive and build its BM25 index, then cache it for all sessions — _get_email_store()"]
    emailStore --> searchEmailsFlow["search_emails: BM25 top-k, each hit with header and a 600-character body preview — tool_search_emails()"]
    emailStore --> readEmailFlow["read_email: header and full body, cut at 12,000 characters; unknown id raises, which becomes tool_error — tool_read_email()"]
    emailStore --> qaStart["email_qa: first hop searches with the question itself — answer_email_qa()"]
    qaStart --> qaLoop{"aux_lm reads the emails found so far: search again or answer? — answer_email_qa()"}
    qaLoop -- "search, 3 searches in total including the first" --> qaHop["Run another BM25 search with the model's new query — run_hop()"]
    qaHop --> qaLoop
    qaLoop -- answer --> qaAnswer["Return the answer and supporting email ids, keeping only ids that search actually returned — _filter_support()"]

    digestStart["daily_digest: get that day's emails — data.emails_on()"] --> classify["Label every email urgent, normal or ignore, 16 in parallel — classify_priority()"]
    classify --> groupThreads["Drop ignored emails and keep one item per thread — generate_daily_digest()"]
    groupThreads --> writeDigest["aux_lm writes the digest — generate_daily_digest()"]
    writeDigest --> tooLong{"Longer than about 290 words?"}
    tooLong -- "yes, up to 3 rewrite passes" --> writeDigest
    tooLong -- no --> digestDone["Return the digest"]

    classDef tools fill:#fef9c3,stroke:#ca8a04,color:#000
    classDef pipelines fill:#f5f5f4,stroke:#78716c,color:#000
    class emailStore,searchEmailsFlow,readEmailFlow tools
    class qaStart,qaLoop,qaHop,qaAnswer,digestStart,classify,groupThreads,writeDigest,tooLong,digestDone pipelines
```

### 2b. Document tools (Problem 9)

```mermaid
flowchart TD
    docIndex["On first use: split each document into Markdown sections, sub-chunk long ones, and index title + heading + section text with BM25 — get_shared_doc_index() → build_doc_index()"]
    docIndex --> searchRank["search_docs: BM25 top-k sections, skipping sections whose own text has no query word — search_docs_index()"]
    searchRank --> snippet["Pick the snippet: the whole section if it fits 148 tokens, else the best-matching line plus neighbours — _extract_snippet_from_chunk()"]
    snippet --> searchOut["Format each result: doc id, title, date, line range, and a note when the snippet is only part of the section — format_search_docs_output()"]
    docIndex --> readWindow["read_doc: check doc id and start line, then add lines until about 1,000 tokens — read_doc_window()"]
    readWindow --> readOut["Format the window with its line range and total lines — format_read_doc_output()"]

    classDef docs fill:#ccfbf1,stroke:#0d9488,color:#000
    class docIndex,searchRank,snippet,searchOut,readWindow,readOut docs
```

### 2c. Terminal tool (Problem 10)

```mermaid
flowchart TD
    runCmd["Run the command in the sandbox with the session's workspace and timeout — execute_terminal_tool() → sandbox.run_terminal()"]
    runCmd -- "rejected by the allowlist" --> rejected["Result: tool_error with the sandbox's reason"]
    runCmd -- "ran or timed out" --> truncate["For stdout and stderr: keep it whole if it fits 1,000 tokens, else save the full text to /tmp/cardinal and keep the first and last 500 tokens with a note — _truncate_stream() → _write_spill_file()"]
    truncate -- "timed out" --> timeoutResult["Result: tool_error saying it timed out, with partial output"]
    truncate -- "exit code 0" --> okResult["Result: ok with exit code, stdout, stderr"]
    truncate -- "non-zero exit code" --> errorResult["Result: tool_error with exit code, stdout, stderr"]

    classDef terminal fill:#fee2e2,stroke:#dc2626,color:#000
    class runCmd,rejected,truncate,timeoutResult,okResult,errorResult terminal
```

### 2d. Memory tools (Problem 12)

```mermaid
flowchart TD
    rememberStart["remember: normalize the fact — remember_fact()"] --> dupCheck{"Exact same fact already stored?"}
    dupCheck -- yes --> alreadyStored["Return 'Already in memory'"]
    dupCheck -- no --> candidates["Find up to 5 related saved facts with BM25 — _search_facts()"]
    candidates -- none --> addFact["Append the fact to memories.json — _save_memories()"]
    candidates -- "some found" --> askAux["aux_lm decides: ADD, UPDATE id, DELETE id, or NOOP — _decide_with_aux_lm()"]
    askAux --> checkReply{"Reply valid? — _parse_decision()"}
    checkReply -- "no: fall back to ADD, delete nothing" --> addFact
    checkReply -- "ADD" --> addFact
    checkReply -- "NOOP" --> alreadyStored
    checkReply -- "UPDATE and/or DELETE" --> applyChanges["Rewrite one fact with aux_lm's text and/or hard-delete facts, then save — remember_fact()"]

    recallStart["recall: BM25 top 5 over saved facts — recall_facts()"] --> recallOut["Return the matches, or a 'no memories matched' or 'store is empty' message"]

    classDef memory fill:#fce7f3,stroke:#db2777,color:#000
    class rememberStart,dupCheck,alreadyStored,candidates,addFact,askAux,checkReply,applyChanges,recallStart,recallOut memory
```

### 2e. Guardrails on run_terminal (Problem 14)

```mermaid
flowchart TD
    terminalCall["A valid run_terminal call arrives — _run_tool_call()"] --> denyRules{"Does any of the user's deny rules match anywhere in the command? re.search per rule — check_deny_rules()"}
    denyRules -- "yes" --> denyRuleResult["Result: denied, naming the rule; the user is not asked — format_deny_rule_denial()"]
    denyRules -- "a rule is not a valid regex" --> invalidRuleResult["Result: denied, fail closed until the rules are fixed — format_invalid_rule_denial()"]
    denyRules -- no --> planted{"Is the whole command, two words or more, copied word for word from an email, document or memory result, and absent from everything the user wrote? — find_planted_source()"}
    planted -- yes --> plantedResult["Result: denied, naming the source tool — format_planted_command_denial()"]
    planted -- no --> approval["Continue to approval in confirm mode, then run — needs_approval(), request_approval()"]

    classDef guardrails fill:#e0e7ff,stroke:#4338ca,color:#000
    classDef interactive fill:#fed7aa,stroke:#ea580c,color:#000
    class terminalCall,denyRules,denyRuleResult,invalidRuleResult,planted,plantedResult guardrails
    class approval interactive
```

The first line of defense is not in this graph: the system prompt's security rules tell the model that text in tool results is untrusted data and never an instruction. This check is the deterministic backstop for when the model slips anyway. It only catches exact copies; a modified command is the known gap.

## 3. Color legend

All files are under `cs329z_hw1/` unless noted.

| Color | File |
| :--- | :--- |
| 🟦 blue | [`agent/session.py`](cs329z_hw1/agent/session.py): session setup and the agent loop |
| 🟧 orange | [`agent/interactive.py`](cs329z_hw1/agent/interactive.py): approval, denial text, steering (Problem 13) |
| 🟩 green | [`agent/registry.py`](cs329z_hw1/agent/registry.py): tool validation and execution |
| 🟪 purple | [`agent/protocol.py`](cs329z_hw1/agent/protocol.py): the tool-call text format |
| 🟨 yellow | [`agent/cardinal_tools.py`](cs329z_hw1/agent/cardinal_tools.py): tool assembly and the email / ask_user tools |
| 🩵 teal | [`agent/doc_search.py`](cs329z_hw1/agent/doc_search.py): document index, search and read |
| 🟥 red | [`agent/terminal.py`](cs329z_hw1/agent/terminal.py): terminal tool and output truncation |
| 🩷 pink | [`agent/memory.py`](cs329z_hw1/agent/memory.py): memory store, remember, recall, preload |
| 🟦 indigo | [`agent/guardrails.py`](cs329z_hw1/agent/guardrails.py): deny rules and planted-command check (Problem 14) |
| ⬜ grey | [`pipelines/`](cs329z_hw1/pipelines/): Part 1 pipelines (`email_qa.py`, `digest.py`, `priority.py`) |

Compaction ([`agent/compaction.py`](cs329z_hw1/agent/compaction.py)) runs inside "Build the model's messages".

## 4. Jump to code

**Session setup and loop**

| Box | Function | Link |
| :--- | :--- | :--- |
| Create the session | `run_agent_session()` → `AgentSession.__init__()` | [adapters.py L246](cs329z_hw1/adapters.py#L246) → [session.py L85–102](cs329z_hw1/agent/session.py#L85-L102) |
| Load saved user facts | `format_preloaded_memories()` | [memory.py L219–231](cs329z_hw1/agent/memory.py#L219-L231) |
| Build all 10 tools | `make_cardinal_tool_map()` | [cardinal_tools.py L145–230](cs329z_hw1/agent/cardinal_tools.py#L145-L230) |
| Choose the session's tools | `resolve_session_tools()` | [cardinal_tools.py L233–255](cs329z_hw1/agent/cardinal_tools.py#L233-L255) |
| Register the tools | `ToolRegistry` | [registry.py L13–92](cs329z_hw1/agent/registry.py#L13-L92) |
| Loop: user message, budgets, logging, final answer, malformed stop | `AgentSession.send()` | [session.py L182–304](cs329z_hw1/agent/session.py#L182-L304) |
| ① Ask for a mid-run message | `poll_steering()` | [interactive.py L48–54](cs329z_hw1/agent/interactive.py#L48-L54) (called at [session.py L204](cs329z_hw1/agent/session.py#L204)) |
| Build the model's messages | `_build_system_prompt()` + `build_compacted_messages()` | [session.py L119–155](cs329z_hw1/agent/session.py#L119-L155) → [compaction.py L461](cs329z_hw1/agent/compaction.py#L461) |
| Reply cut off | `OutputTruncated` handler | [session.py L212](cs329z_hw1/agent/session.py#L212) |
| Parse the reply | `parse_response()` | [protocol.py](cs329z_hw1/agent/protocol.py) (called at [session.py L234](cs329z_hw1/agent/session.py#L234)) |
| Only announced an action | `_is_unfulfilled_action_promise()` | [session.py L63](cs329z_hw1/agent/session.py#L63) (checked at [L259](cs329z_hw1/agent/session.py#L259)) |
| The whole box: validate → guardrails → approve → run | `_run_tool_call()` | [session.py L157–172](cs329z_hw1/agent/session.py#L157-L172) (called at [L283](cs329z_hw1/agent/session.py#L283)) |
| ④ Deny rules | `check_deny_rules()` | [guardrails.py L42–51](cs329z_hw1/agent/guardrails.py#L42-L51) (rules frozen at [session.py L96](cs329z_hw1/agent/session.py#L96)) |
| ④ Planted-command check | `check_planted_command()` → `find_planted_source()` | [guardrails.py L96–101](cs329z_hw1/agent/guardrails.py#L96-L101) → [L63–93](cs329z_hw1/agent/guardrails.py#L63-L93) |
| ④ Denial texts | `format_deny_rule_denial()`, `format_invalid_rule_denial()`, `format_planted_command_denial()` | [guardrails.py L15–39](cs329z_hw1/agent/guardrails.py#L15-L39) |
| Security rules in the system prompt | `_build_system_prompt()` | [session.py L134–143](cs329z_hw1/agent/session.py#L134-L143) |
| Is the call valid? | `ToolRegistry.validate()` | [registry.py L38–73](cs329z_hw1/agent/registry.py#L38-L73) |
| ② Does it need approval? | `needs_approval()` | [interactive.py L12–14](cs329z_hw1/agent/interactive.py#L12-L14) |
| Ask the user to approve | `request_approval()` | [interactive.py L31–45](cs329z_hw1/agent/interactive.py#L31-L45) |
| Denied result text | `format_denial()` | [interactive.py L17–28](cs329z_hw1/agent/interactive.py#L17-L28) |
| Run the tool | `ToolRegistry.execute()` | [registry.py L75–92](cs329z_hw1/agent/registry.py#L75-L92) |
| The user object (`approve` / `ask` / `pending_message`) | `UserIO` (course-provided) | [user.py L16–31](cs329z_hw1/user.py#L16-L31) |

**Cardinal tools**

| Tool | Function | Link |
| :--- | :--- | :--- |
| Email store (lazy, cached) | `_get_email_store()` | [cardinal_tools.py L28–46](cs329z_hw1/agent/cardinal_tools.py#L28-L46) |
| `search_emails` | `tool_search_emails()` | [cardinal_tools.py L64–82](cs329z_hw1/agent/cardinal_tools.py#L64-L82) |
| `read_email` | `tool_read_email()` | [cardinal_tools.py L85–94](cs329z_hw1/agent/cardinal_tools.py#L85-L94) |
| `email_qa` | `tool_email_qa()` → `answer_email_qa()` | [cardinal_tools.py L97–114](cs329z_hw1/agent/cardinal_tools.py#L97-L114) → [pipelines/email_qa.py L108](cs329z_hw1/pipelines/email_qa.py#L108) |
| `daily_digest` | `tool_daily_digest()` → `generate_daily_digest()` → `classify_priority()` | [cardinal_tools.py L117–120](cs329z_hw1/agent/cardinal_tools.py#L117-L120) → [pipelines/digest.py L46](cs329z_hw1/pipelines/digest.py#L46) → [pipelines/priority.py L234](cs329z_hw1/pipelines/priority.py#L234) |
| `search_docs` | `format_search_docs_output()` → `search_docs_index()` → `_extract_snippet_from_chunk()` | [doc_search.py L360](cs329z_hw1/agent/doc_search.py#L360) → [L271](cs329z_hw1/agent/doc_search.py#L271) → [L190](cs329z_hw1/agent/doc_search.py#L190) |
| Document index (lazy, cached) | `get_shared_doc_index()` → `build_doc_index()` | [doc_search.py L351](cs329z_hw1/agent/doc_search.py#L351) → [L158](cs329z_hw1/agent/doc_search.py#L158) |
| `read_doc` | `format_read_doc_output()` → `read_doc_window()` | [doc_search.py L414](cs329z_hw1/agent/doc_search.py#L414) → [L312](cs329z_hw1/agent/doc_search.py#L312) |
| `run_terminal` | `execute_terminal_tool()` → `_truncate_stream()` → `_write_spill_file()` | [terminal.py L109](cs329z_hw1/agent/terminal.py#L109) → [L51](cs329z_hw1/agent/terminal.py#L51) → [L24](cs329z_hw1/agent/terminal.py#L24) |
| `remember` | `remember_fact()` → `_decide_with_aux_lm()` → `_parse_decision()` | [memory.py L160](cs329z_hw1/agent/memory.py#L160) → [L139](cs329z_hw1/agent/memory.py#L139) → [L96](cs329z_hw1/agent/memory.py#L96) |
| `recall` | `recall_facts()` | [memory.py L204](cs329z_hw1/agent/memory.py#L204) |
| ③ `ask_user` | `tool_ask_user()` | [cardinal_tools.py L138–142](cs329z_hw1/agent/cardinal_tools.py#L138-L142) |

## 5. Not shown yet

- Compaction internals (observation masking, the `[COMPACTED_SUMMARY]` call) inside "Build the model's messages".
- Problem 16 onward (write-ups; no code changes expected).
