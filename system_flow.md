# Cardinal agent: system flow

Living diagram of how one `AgentSession.send()` call flows through the harness. Update it whenever a problem adds or changes a component.

**Last updated:** Problem 13 (`interactive`).

## Flow of `AgentSession.send()`

Box color = file (legend below). ①–③ mark the Problem 13 additions.

```mermaid
flowchart TD
    appendUserMessage["Append the user's message to the transcript — send()"] --> budgetCheck{"Turn and token budget left? — send()"}
    budgetCheck -- no --> stopOnBudget["Stop: return status max_turns or token_budget — send()"]
    budgetCheck -- yes --> pollSteering["① Ask the user for a message sent mid-run — poll_steering() → config.user.pending_message()"]
    pollSteering -- "returns a message" --> appendSteeringMessage["Append it to the transcript as a user event — poll_steering()"]
    pollSteering -- "returns None" --> buildMessages
    appendSteeringMessage --> buildMessages["Build the model's messages: system prompt + compacted history — _build_messages() → build_compacted_messages()"]
    buildMessages --> callModel["Call the model — self.lm(messages)"]
    callModel --> parseReply["Log the reply and parse it — parse_response()"]
    parseReply -- "malformed reply" --> logMalformedReply["Log an error and count the malformed reply — send()"]
    logMalformedReply --> budgetCheck
    parseReply -- "no tool call" --> returnFinalAnswer["Final answer: return status done — send()"]
    parseReply -- "tool call" --> logToolCall["Log the tool call — send()"]
    logToolCall --> validateCall

    subgraph runToolCall ["_run_tool_call()"]
        validateCall{"Is the call valid? — registry.validate()"}
        validateCall -- no --> invalidCallResult["Result: unknown_tool or invalid_args — registry.validate()"]
        validateCall -- yes --> needsApproval{"② Does it need approval? confirm mode and read_only False — needs_approval()"}
        needsApproval -- no --> executeTool["Run the tool — registry.execute()"]
        needsApproval -- yes --> requestApproval["Ask the user to approve the call — request_approval() → config.user.approve()"]
        requestApproval -- approved --> executeTool
        requestApproval -- "denied, no user, or approve raised" --> deniedResult["Result: denied, with the user's reason — format_denial()"]
    end

    executeTool --> askUserTool["③ If the tool is ask_user, put the question to the user — tool_ask_user() → config.user.ask()"]
    askUserTool --> logToolResult
    invalidCallResult --> logToolResult["Log the tool result — send()"]
    deniedResult --> logToolResult
    logToolResult --> budgetCheck

    classDef session fill:#dbeafe,stroke:#2563eb,color:#000
    classDef interactive fill:#fed7aa,stroke:#ea580c,color:#000
    classDef registry fill:#dcfce7,stroke:#16a34a,color:#000
    classDef protocol fill:#ede9fe,stroke:#7c3aed,color:#000
    classDef tools fill:#fef9c3,stroke:#ca8a04,color:#000
    class appendUserMessage,budgetCheck,stopOnBudget,buildMessages,callModel,logMalformedReply,returnFinalAnswer,logToolCall,logToolResult session
    class pollSteering,appendSteeringMessage,needsApproval,requestApproval,deniedResult interactive
    class validateCall,invalidCallResult,executeTool registry
    class parseReply protocol
    class askUserTool tools
```

## Color legend

All files are under `cs329z_hw1/agent/`.

| Color | File |
| :--- | :--- |
| 🟦 blue | [`session.py`](cs329z_hw1/agent/session.py): the agent loop |
| 🟧 orange | [`interactive.py`](cs329z_hw1/agent/interactive.py): approval, denial text, steering (Problem 13) |
| 🟩 green | [`registry.py`](cs329z_hw1/agent/registry.py): tool validation and execution |
| 🟪 purple | [`protocol.py`](cs329z_hw1/agent/protocol.py): the tool-call text format |
| 🟨 yellow | [`cardinal_tools.py`](cs329z_hw1/agent/cardinal_tools.py): the Cardinal tools |

## Jump to code

| Box | Function | Link |
| :--- | :--- | :--- |
| Append user message, budget check, logging, final answer | `AgentSession.send()` | [session.py L159–281](cs329z_hw1/agent/session.py#L159-L281) |
| ① Ask for a mid-run message | `poll_steering()` | [interactive.py L48–54](cs329z_hw1/agent/interactive.py#L48-L54) (called at [session.py L181](cs329z_hw1/agent/session.py#L181)) |
| Build the model's messages | `_build_messages()` → `build_compacted_messages()` | [session.py L129–137](cs329z_hw1/agent/session.py#L129-L137) → [compaction.py L455](cs329z_hw1/agent/compaction.py#L455) |
| Parse the reply | `parse_response()` | [protocol.py](cs329z_hw1/agent/protocol.py) (called at [session.py L211](cs329z_hw1/agent/session.py#L211)) |
| The whole box: validate → approve → run | `_run_tool_call()` | [session.py L139–149](cs329z_hw1/agent/session.py#L139-L149) (called at [L259](cs329z_hw1/agent/session.py#L259)) |
| Is the call valid? | `ToolRegistry.validate()` | [registry.py L38–73](cs329z_hw1/agent/registry.py#L38-L73) |
| ② Does it need approval? | `needs_approval()` | [interactive.py L12–14](cs329z_hw1/agent/interactive.py#L12-L14) |
| Ask the user to approve | `request_approval()` | [interactive.py L31–45](cs329z_hw1/agent/interactive.py#L31-L45) |
| Denied result text | `format_denial()` | [interactive.py L17–28](cs329z_hw1/agent/interactive.py#L17-L28) |
| Run the tool | `ToolRegistry.execute()` | [registry.py L75–92](cs329z_hw1/agent/registry.py#L75-L92) |
| ③ `ask_user` | `tool_ask_user()` | [cardinal_tools.py L138](cs329z_hw1/agent/cardinal_tools.py#L138) |
| The user object (`approve` / `ask` / `pending_message`) | `UserIO` (course-provided) | [user.py L16–31](cs329z_hw1/user.py#L16-L31) |

## Not shown in this graph (yet)

- What happens inside each Cardinal tool (search, terminal truncation, memory `ADD`/`UPDATE`/`DELETE`/`NOOP`).
- Session setup in `AgentSession.__init__` (tool resolution, memory preload into the system prompt).
- Problem 14 (`guardrails`) and later problems.
