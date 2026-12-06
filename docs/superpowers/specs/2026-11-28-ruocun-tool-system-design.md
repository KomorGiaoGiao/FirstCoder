# RuoCun-Style Tool System Migration

Status: Approved; OS sandbox removed at the user's request on 2026-11-28. Legacy tool compatibility removed at the user's request on 2026-12-06.

## Problem

The supplied DeepSeek run completed the order-settlement change and passed the independent acceptance suite, but its execution used 17 tool calls, including seven failures. The reported failures include an invented `python3_exec` tool name, a GNU-style `sed` invocation on macOS, and a temporary script written to `/tmp` despite the task's project-directory instruction. These figures are from the supplied run summary; the raw call transcript has not been independently inspected.

FirstCoder currently has a synchronous `Tool` executor contract, a registry wrapper for permissions, a separate `ToolExecutor`, and generic Shell/Python process helpers. Its process boundary validates the requested working directory but does not constrain filesystem writes made by an approved subprocess. Tool visibility is assembled in `AgentLoop`, while the user-facing descriptions only partially express the intended routing.

## Decision

Replace the FirstCoder tool architecture with the RuoCun tool design, adapted to FirstCoder's existing session and product services. This is a port of the tool architecture and matching implementation patterns, not a copy of unrelated RuoCun features such as its task scheduler, memory subsystem, or TUI.

The new tool contract will mirror RuoCun's `Tool` and `ToolContext` shape: canonical name, localized descriptions, JSON schema, capability/effect metadata, and an asynchronous handler that receives a typed per-call context. A single registry will own registration, schema validation, model-visible definitions, permission-mode filtering, and deferred-tool activation/search. Deferred tools will not be sent to the provider until activated.

An RuoCun-style batch executor will own call normalization, validation, permission authorization, safe read-only parallel batches, write/execute ordering, execution-intent/result journaling, and one result for every provider tool-call ID. It will adapt FirstCoder's existing `PermissionManager`, pending-confirmation flow, prewrite review, cancellation, telemetry, and append-only session writer. `AgentLoop` will remain responsible for model turns and context preparation, not individual tool policy branches.

The core model-facing tool names will match RuoCun: `Read`, `Write`, `Edit`, `Glob`, `Grep`, `ListDir`, and `Bash`. File reads and edits will route through those dedicated tools; Shell will be for project commands and system operations. FirstCoder's `view`, `ls`, `shell`, `python_exec`, `apply_patch`, and standalone file `delete` names will leave the provider-visible tool surface. Short Python snippets can run through `Bash` using the installed interpreter. Unknown tool calls will return the available canonical names and a close suggestion, but will never be silently aliased or executed. FirstCoder-only task, process, background, MCP, Git, and planning tools will use the same RuoCun contract and visibility rules rather than retaining the old executor interface.

Shell and long-running processes execute approved commands directly on the host. The user superseded the initial sandbox decision on 2026-11-28: remove Seatbelt, Bubblewrap, MXC, frozen command plans and their preparation hooks. Existing permission confirmation, prewrite review, cwd/path validation, sensitive-environment filtering, timeout and cancellation remain. The model instructions identify the platform and Shell dialect and direct ordinary file edits through dedicated tools.

FirstCoder's existing task-plan tools, background/delegate tools, MCP tools, process manager, permissions UI, provider adapters, session format, and TUI will be retained as handlers or adapters behind the new registry. The old `Tool.executor` contract, permission-aware registry wrapper, and duplicate tool-dispatch entry points will be removed after cutover. Session recovery is a strict version boundary: only the current `v3` event schema can resume or fork. Older session files are retained without migration or replay. Pending calls use their canonical tool name directly; there is no legacy tool-name adapter. Retired `python_exec`, `apply_patch`, and `delete` implementations, public factories, preview branches and runtime allowlists are removed. Existing uncommitted work in the checkout must be preserved; migration edits to already-modified files require reviewing their current diffs first.

Because substantial RuoCun implementation code will be ported, the migration will retain the RuoCun MIT copyright and license notice in a third-party license/notice file.

## Alternatives

1. Copy the entire RuoCun tool subsystem and its adjacent services. This is the closest line-for-line copy, but pulls in RuoCun-only agent, task, hook, and persistence dependencies and would replace FirstCoder product behavior unnecessarily.
2. Port the RuoCun tool contract, registry, batch executor, exact core tool names and tool routing, while adapting FirstCoder-specific tools and services. This is the selected approach; the initially included platform Shell sandbox was subsequently removed at the user's request.
3. Keep the current architecture and only strengthen prompts or error text. This is smaller, but leaves the subprocess write boundary unenforced and preserves the execution split the user asked to discard.

## Data Flow

1. The loop asks the registry for tools visible in the current mode and activated state.
2. The provider returns calls; the batch executor validates canonical names and schemas before authorization or side effects.
3. Authorization and prewrite review complete before dispatch. Persistent effects record intent before execution and result after execution.
4. Native file tools apply path approval. Bash and process_start execute authorized commands directly with cwd checks and filtered environment variables.
5. Each call is settled exactly once into FirstCoder's session log. Pending user confirmation returns control to the existing TUI flow.

## Migration and Verification

1. Add the new typed tool contract, context, registry, mode visibility, deferred activation, and tests for exact schemas and unknown-tool suggestions.
2. Convert the existing FirstCoder tool inventory to async handlers, group tools by capability, replace legacy core names with RuoCun's exact core names, remove standalone `python_exec`/`apply_patch`/`delete`, and replace Shell/file-operation prompt guidance.
3. Retain the existing direct subprocess helpers and remove platform sandbox dependencies and frozen-plan preparation.
4. Route model tool-call batches through the new executor while preserving FirstCoder session settlement, permission resume, background jobs, MCP, and task-plan behaviors; then remove the old dispatcher and registry wrapper.
5. Run focused registry, tool batch, permission, file path, subprocess, background/MCP and agent-loop tests, then the full pytest suite. Verify that authorized Bash and long-running processes run without OS sandbox restrictions while existing permission checks remain enforced.
6. Re-run the order-settlement task with DeepSeek and the same independent acceptance tests. Compare tool-call failures, invalid tool names, command portability failures, and file writes outside the project against the supplied baseline.

## Risks and Boundaries

- Approved commands run with the host user's normal access. cwd/path validation does not constrain filesystem accesses made internally by child processes; the agent must follow user-specified directory constraints.
- The former Seatbelt/Bubblewrap/MXC package and its tests have been removed; no platform sandbox installation is required.
- The migration must preserve tool-result ordering and exactly-once settlement for interrupted or permission-paused calls.
- The task-run result is not a substitute for a raw-call audit. The final benchmark comparison must report exactly which evidence was collected.
