# RuoCun Tool System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Execute inline; parallel agents are not authorized in this session.

**Goal:** Replace FirstCoder's tool contract, visibility and dispatch with the approved RuoCun design while preserving its product services and session evidence.

**Architecture:** `Tool` owns name, descriptions, JSON schema, capability, effect metadata and an async `(arguments, context)` handler. `ToolRegistry` validates and filters definitions; `ToolBatchExecutor` authorizes, journals and settles calls. Approved commands execute directly through the existing subprocess helpers.

**Tech Stack:** Python, dataclasses, AnyIO, pytest.

**Scope update (2026-12-06):** Remove legacy tool implementations and pending-call translation. Resume and fork accept only the current `v3` event schema, with no migration of older sessions.

**Scope update (2026-11-28):** The user requested removal of the OS sandbox. The original platform-sandbox task is superseded by direct host execution below; retain the tool architecture and existing permission controls.

**Spec:** `docs/superpowers/specs/2026-11-28-ruocun-tool-system-design.md`

## Global Constraints

- Core provider names are `Read`, `Write`, `Edit`, `Glob`, `Grep`, `ListDir`, `Bash`.
- Do not expose `view`, `ls`, `shell`, `python_exec`, `apply_patch`, or standalone `delete` in new requests.
- Validate before permissions, review, intent recording or side effects; unknown names suggest canonical names without executing aliases.
- Use the current `v3` session event schema; reject old sessions before bootstrap or side effects. Preserve permissions UI, prewrite review, cancellation, telemetry, task planning, background/delegate, MCP and process management.
- Bash/process_start execute approved commands on the host without an OS sandbox; preserve cwd validation, environment filtering and permissions.
- Preserve all pre-existing dirty edits; inspect overlapping diffs before editing. Work in `codex/ruocun-tool-system` in the existing checkout so the approved current behavior is retained.
- Keep RuoCun's MIT notice for substantial copied code; no secrets or raw sessions in tracked files.

## File boundaries

- `firstcoder/tools/types.py`: async Tool/ToolContext/capability/result contracts.
- `firstcoder/tools/schema.py`: RuoCun-style JSON-schema validation.
- `firstcoder/tools/registry.py`: sole registry, validation, mode and deferred/MCP visibility, permission preflight.
- `firstcoder/tools/tool_batch.py`: sole batch dispatcher, settlement, review, background and cancellation (move the existing product adapters here and replace name-based parallel policy).
- `firstcoder/tools/permission_requests.py`: pure permission request construction; remove the wrapper module after cutover.
- `firstcoder/utils/introspection.py`: adapt ordinary Python business functions to async handlers, without retaining Tool.executor.
- `firstcoder/tools/{builtin,session_registry,descriptions}.py`, individual factories and `firstcoder/mcp/{adapter,search}.py`: contract consumers and canonical core tools.
- `firstcoder/utils/execution_sandbox.py`, `firstcoder/agent/processes.py`: direct subprocess execution with existing cwd/environment helpers; no platform sandbox package.
- `firstcoder/agent/{loop,session,background,subagent,execution_evidence,runtime_capabilities}.py`, `firstcoder/context/prompts/agent_instructions.md`: integrate registry/executor and canonical routing.
- Session recovery uses canonical calls directly; delete `firstcoder/tools/legacy.py` and retired `python_exec`, `apply_patch`, and `delete` implementations.
- `tests/`: contract, schema, batch, subprocess, permission/resume, MCP/background and agent tests; update old contract fixtures to the new contract.

### Task 1: Contract and registry

**Interfaces:** `Tool(name, description, schema, capability, handler, description_en=None, should_defer=False, persistent_effect=False, permission=None)`; `ToolContext(workspace_root, cwd=None, cancellation_token=None, search_tools=None)`; `ToolRegistry.validate(name, arguments) -> dict`; `await registry.dispatch(name, arguments, context) -> ToolResult`.

- [ ] Add contract tests for async dispatch, required/unknown/wrong-type arguments, canonical unknown-name suggestions, deferred activation and plan-mode exclusion.

```python
def test_unknown_name_does_not_run_handler(registry):
    result = registry.execute("python3_exec", {})
    assert not result.ok
    assert "Bash" in result.content
```

- [ ] Run `.venv/bin/python -m pytest tests/test_tools.py tests/test_introspection.py -q` to capture existing schema failures and new contract failures.
- [ ] Replace the executor protocol with the context/async handler contract, port schema validation, and make registry own validation, visibility and permission preflight. Keep sync convenience execution as a bridge to the same async dispatcher.
- [ ] Adapt all factories to `tool_from_function()` or explicit async handlers; remove `.executor` and migrate tests that construct Tool directly.
- [ ] Run focused contract, introspection and permission registry tests; inspect only this task's diff before committing owned changes.

### Task 2: Canonical tools and routing

**Interfaces:** builtin/session registries return the unified `ToolRegistry`; provider definitions are generated from canonical Tool metadata, with no aliases.

- [ ] Add the exact provider-surface assertion:

```python
assert {"Read", "Write", "Edit", "Glob", "Grep", "ListDir", "Bash"} <= set(registry.names())
assert not {"view", "ls", "shell", "python_exec", "apply_patch", "delete"} & set(registry.names())
```

- [ ] Run `.venv/bin/python -m pytest tests/test_read_tools.py tests/test_mutation_tools.py tests/test_execution_tools.py -q`.
- [ ] Canonicalize core factories/results, remove obsolete builtins, update descriptions and dedicated file-tool guidance; retain FirstCoder extra tools through the same contract.
- [ ] Add `ToolSearch` and move deferred/MCP activation into registry; provider schemas obey current mode and runtime capability filters.
- [ ] Update affected fixture names and run file tools, task-plan, MCP and provider-surface tests.

### Task 3: Batch execution, permissions and recovery

**Interfaces:** `ToolBatchExecutor.execute_interactive(calls)` and its async entry point retain FirstCoder `ToolExecutionState`; all dispatch routes call registry validation/dispatch. Permission-confirmed calls skip only approval, never validation.

- [ ] Add tests that invalid arguments do not request approval or record intent, persistent effects never overlap, ordered read results settle once, and denied/deferred calls cannot bypass visibility.

```python
assert not executor.can_execute_in_parallel(ToolCall(id="w", name="Write", arguments={}))
```

- [ ] Run `.venv/bin/python -m pytest tests/test_agent_tool_flow.py tests/test_tool_execution_parallel.py tests/test_prewrite_review.py -q`.
- [ ] Move product batch behavior to `tools/tool_batch.py`, replace name allowlists with capability/effect policy, add durable execution-intent events before persistent effects, and route Loop through it.
- [ ] Remove `PermissionAwareToolRegistry` and old agent dispatcher; session uses registry preflight and dispatch directly. Remove legacy pending-call translation and its duplicate dispatch field; recover canonical calls directly. Bump the session event schema to `v3` and reject older logs before bootstrap or side effects.
- [ ] Run permission, interrupted/resumed call, background/delegate, task-plan and agent tool-flow tests.

### Task 4: Direct subprocess execution (supersedes OS sandbox)

- [x] Add real-process tests proving that authorized Bash and process_start commands run with the host user's normal filesystem access.
- [x] Remove the platform sandbox package, frozen-plan fields, preparation hooks and obsolete sandbox tests.
- [x] Restore direct launch for Bash, diagnostics and process_start; retain cwd checks, environment filtering, permissions, timeout and cancellation.
- [x] Run focused execution, registry, permission and agent tool-flow tests: 65 passed.
- [x] Run the complete regression suite after removal: 1470 passed, 1 skipped in 59.02 seconds. `git diff --check` passed; no platform-sandbox imports or frozen-plan references remain in production/tests.

### Task 5: Full integration and cleanup

**Interfaces:** existing TUI/session/provider APIs retain their public behavior; new tools and batch executor are the only execution architecture.

- [ ] Assert no production `.executor`, wrapper or old dispatcher references remain and ordinary requests contain no obsolete core names.

```sh
rg -n '\.executor|PermissionAwareToolRegistry|agent\.tool_execution' firstcoder
```

- [ ] Run the narrow affected suites, then `.venv/bin/python -m pytest -q`; repair regressions without overwriting unrelated work.
- [ ] Update design status, implementation checklist and docs to the observed behavior; include third-party provenance and the direct host execution boundary.
- [ ] Review the complete owned diff and validate imports/formatting; report tests and remaining platform limits.

### Task 6: Real DeepSeek regression

**Interfaces:** use the existing order-settlement fixture, original public and independent verifier, and configured official `deepseek-flash` without exposing credentials.

- [ ] Locate the original fixture/transcript and command, and verify model/provider selection from configuration names and invocation.
- [ ] Run the same task and independent verifier; record outcome, model/tool call counts, retries, invalid-name failures and command portability failures.
- [ ] If the original fixture or credentials are unavailable, report the exact missing evidence and retain the completed offline integration results; do not invent baseline equivalence.
- [ ] Summarize code changes, test evidence and measured regression outcomes, identifying which code snapshot produced each real run.
