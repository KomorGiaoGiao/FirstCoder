# RuoCun-Style Tool System Migration

Status: Draft for user review

## Problem

The supplied DeepSeek run completed the order-settlement change and passed the independent acceptance suite, but its execution used 17 tool calls, including seven failures. The reported failures include an invented `python3_exec` tool name, a GNU-style `sed` invocation on macOS, and a temporary script written to `/tmp` despite the task's project-directory instruction. These figures are from the supplied run summary; the raw call transcript has not been independently inspected.

FirstCoder currently has a synchronous `Tool` executor contract, a registry wrapper for permissions, a separate `ToolExecutor`, and generic Shell/Python process helpers. Its process boundary validates the requested working directory but does not constrain filesystem writes made by an approved subprocess. Tool visibility is assembled in `AgentLoop`, while the user-facing descriptions only partially express the intended routing.

## Decision

Replace the FirstCoder tool architecture with the RuoCun tool design, adapted to FirstCoder's existing session and product services. This is a port of the tool architecture and matching implementation patterns, not a copy of unrelated RuoCun features such as its task scheduler, memory subsystem, or TUI.

The new tool contract will mirror RuoCun's `Tool` and `ToolContext` shape: canonical name, localized descriptions, JSON schema, capability/effect metadata, and an asynchronous handler that receives a typed per-call context. A single registry will own registration, schema validation, model-visible definitions, permission-mode filtering, and deferred-tool activation/search. Deferred tools will not be sent to the provider until activated.

An RuoCun-style batch executor will own call normalization, validation, permission authorization, safe read-only parallel batches, write/execute ordering, execution-intent/result journaling, and one result for every provider tool-call ID. It will adapt FirstCoder's existing `PermissionManager`, pending-confirmation flow, prewrite review, cancellation, telemetry, and append-only session writer. `AgentLoop` will remain responsible for model turns and context preparation, not individual tool policy branches.

The core model-facing tool names will match RuoCun: `Read`, `Write`, `Edit`, `Glob`, `Grep`, `ListDir`, and `Bash`. File reads and edits will route through those dedicated tools; Shell will be for project commands and system operations. FirstCoder's `view`, `ls`, `shell`, `python_exec`, `apply_patch`, and standalone file `delete` names will leave the provider-visible tool surface. Short Python snippets can run through `Bash` using the installed interpreter. Unknown tool calls will return the available canonical names and a close suggestion, but will never be silently aliased or executed. FirstCoder-only task, process, background, MCP, Git, and planning tools will use the same RuoCun contract and visibility rules rather than retaining the old executor interface.

Shell execution will use RuoCun-style command plans and a fail-closed operating-system sandbox: Seatbelt on macOS, Bubblewrap on Linux, and MXC on Windows. As selected by the user, the default writable set will match RuoCun: the active workspace plus platform temporary/cache directories. File tools will continue to use path approval, independently of Shell policy. The model instructions will identify the active platform and Shell dialect and direct ordinary file edits away from Shell commands such as `sed`.

FirstCoder's existing task-plan tools, background/delegate tools, MCP tools, process manager, permissions UI, provider adapters, session format, and TUI will be retained as handlers or adapters behind the new registry. The old `Tool.executor` contract, permission-aware registry wrapper, and duplicate tool-dispatch entry points will be removed after cutover. Existing persisted transcripts will remain readable; a narrow resume adapter will handle legacy pending tool calls without exposing old names to new provider requests. Existing uncommitted work in the checkout must be preserved; migration edits to already-modified files require reviewing their current diffs first.

Because substantial RuoCun implementation code will be ported, the migration will retain the RuoCun MIT copyright and license notice in a third-party license/notice file.

## Alternatives

1. Copy the entire RuoCun tool subsystem and its adjacent services. This is the closest line-for-line copy, but pulls in RuoCun-only agent, task, hook, and persistence dependencies and would replace FirstCoder product behavior unnecessarily.
2. Port the RuoCun tool contract, registry, batch executor, exact core tool names, tool routing, and platform Shell boundary, while adapting FirstCoder-specific tools and services. This replaces the old design while keeping the app's existing capabilities and is the selected approach.
3. Keep the current architecture and only strengthen prompts or error text. This is smaller, but leaves the subprocess write boundary unenforced and preserves the execution split the user asked to discard.

## Data Flow

1. The loop asks the registry for tools visible in the current mode and activated state.
2. The provider returns calls; the batch executor validates canonical names and schemas before authorization or side effects.
3. Authorization and prewrite review complete before dispatch. Persistent effects record intent before execution and result after execution.
4. Native file tools apply path approval. Shell calls are frozen into a platform-specific plan and launched inside the selected RuoCun sandbox policy.
5. Each call is settled exactly once into FirstCoder's session log. Pending user confirmation returns control to the existing TUI flow.

## Migration and Verification

1. Add the new typed tool contract, context, registry, mode visibility, deferred activation, and tests for exact schemas and unknown-tool suggestions.
2. Convert the existing FirstCoder tool inventory to async handlers, group tools by capability, replace legacy core names with RuoCun's exact core names, remove standalone `python_exec`/`apply_patch`/`delete`, and replace Shell/file-operation prompt guidance.
3. Port Shell planning and platform sandbox launchers, including missing-backend rejection and the selected RuoCun temporary/cache write exceptions.
4. Route model tool-call batches through the new executor while preserving FirstCoder session settlement, permission resume, background jobs, MCP, and task-plan behaviors; then remove the old dispatcher and registry wrapper.
5. Run focused registry, tool batch, permission, file path, Shell sandbox, background/MCP, and agent-loop tests, then the full pytest suite. Validate on macOS; exercise Linux and Windows sandbox policy builders with platform fakes where native backends are unavailable.
6. Re-run the order-settlement task with DeepSeek and the same independent acceptance tests. Compare tool-call failures, invalid tool names, command portability failures, and file writes outside the project against the supplied baseline.

## Risks and Boundaries

- A strict cross-platform Shell sandbox is security-sensitive. Unsupported or unavailable sandbox backends must fail closed; tests must cover command plans and path policies before enabling execution.
- Matching RuoCun's default policy intentionally permits writes to temporary/cache locations, including `/tmp` on macOS. This is not equivalent to a user instruction that explicitly requires project-only writes.
- Windows MXC integration and external sandbox binaries may require packaging/setup changes. This design does not claim those backends are present on the current host.
- The migration must preserve tool-result ordering and exactly-once settlement for interrupted or permission-paused calls.
- The task-run result is not a substitute for a raw-call audit. The final benchmark comparison must report exactly which evidence was collected.
