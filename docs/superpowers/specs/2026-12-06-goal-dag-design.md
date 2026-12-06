# Goal DAG Execution

The user starts autonomous work explicitly with `/goal <objective>`. Normal
conversation retains its existing behavior. A read-only planner produces a DAG
with observable acceptance criteria and verification actions for every node.
The existing revisioned TaskPlan is the sole execution graph; goal metadata
retains the immutable contract and evaluation evidence.

Harbor's `--benchmark` entry automatically starts fresh tasks through the same
`/goal` command, while retaining the original benchmark specification. Explicit
Goal commands and session-resume messages are passed through unchanged.
Benchmark planner/evaluator conversations inherit the session's benchmark rules
without importing the main conversation; their tools remain read-only.

The host selects one ready node at a time. The implementing agent may use its
ordinary authorized tools, but cannot mutate the host-owned graph. Whenever it
finishes an execution segment, a separate model conversation evaluates the
current node as `continue`, `candidate_complete`, or `blocked`. Every successful
node evaluation triggers this sequence: persist acceptance, complete the node,
record a task switch, run the existing TASK_HASH_CHANGED compaction pipeline,
and only then select the next ready node. Failed evaluations do not trigger a
switch. Ordinary high-watermark compaction remains available within a node.

Evaluator output validation allows three total attempts. Each correction retry
receives the validation error and the same node contract, message anchor, and
execution evidence. Only JSON/schema validation failures are retried; role or
provider failures propagate. Invalid output never increments evaluation counters
or triggers acceptance or compaction, and three invalid outputs pause the goal.
Retries remain subject to the turn's provider-call, timeout, and cancellation limits.

The goal contract, current node, accepted evidence, retry counters, and pending
switch survive JSONL replay. Pausing, cancellation, limits, invalid role output,
provider failures, and failed compaction must never imply completion. Resume
finishes a pending accepted-node transition before executing new work. Ten
evaluations per node, two identical gap fingerprints, and three identical
external blockers bound repeated attempts. Existing provider-call and time
limits also cover hidden planner/evaluator requests. Roles inherit the selected
provider and model options, use fresh conversations, and have a bounded,
read-only tool inventory.

Commands: `/goal <objective>`, `/goal status`, `/goal pause`, `/goal resume`,
`/goal clear`. Clearing cancels unfinished graph nodes and retains history.
Task graph display reuses the existing TaskPlan projection. No parallel legacy
goal driver, graph format, or model-facing completion tool is added.

Validation covers DAG rejection, dependency scheduling, independent evaluations,
main-model graph-mutation refusal, successful-node switch/compaction ordering,
failed-evaluation suppression, pause/resume, pending-switch recovery, role
errors/cancellation/budgets, streaming parity, and app command dispatch.
