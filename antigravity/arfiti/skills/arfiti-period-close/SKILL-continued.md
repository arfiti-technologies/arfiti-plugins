# arfiti-period-close, continued

The second part of `SKILL.md` in this folder. Links are relative to this folder.

## Refusals and unknown outcomes

Every `submit` answer is one of five kinds. Read which before doing anything
else (`GUIDE_WORKFLOW_MANAGEMENT.md`, "Failed execution"):

- **Executed.** Read the rows back (the read-back step).
- **Pending approval** (`status: "pending"`, a `workflow_id`, no record id):
  the organisation's approval lane holds it. Record the workflow id; do
  nothing that depends on it in this session. Then say that you wait for
  it, once per workflow ("A decision comes back to this session"):
  `submit(object_type="managed_agent_run", operation="wait", data=JSON.stringify({"session_id": "<managed_session_id>",
  "workflow_id": "<workflow_id>", "waiting_for": "<one line: what continues
  once this is decided>"}))`.
- **Replay** (`idempotent_replay: true`): the first answer to this key again;
  nothing new was written. Treat it as that first answer.
- **Definite refusal** (`refused: true`, `status: "refused"`,
  `effect_outcome: "no_effect"`, with `reason_code`, `message`,
  `workflow_id`): the server proved nothing was saved. Read `message`. When
  it names a cause you can remove from the records (a field the documents
  state, a stale version, a setup gap a helper can close and you can see),
  remove it and submit again with a **new** idempotency key (the old key plus
  `-r2`, then `-r3`). When the cause is a decision only a person can make, or
  the same refusal returns after one fix, raise a task (kind `question`
  for a missing decision, `system_refusal` when the gateway or the setup is
  in the way). A refusal with a reason is never a dead end and never a
  silent "not done".
- **Unknown** (`status: "posting_unknown"`, `error:
  "workflow_result_unavailable"`, `effect_outcome: "unknown"`, often with
  `failure_code`, `failure_reason` and `next_step`): the reason says why the
  operation failed; it does not prove that nothing was saved. Reconciliation,
  bank and card refusals (including `card_transaction.attach_receipt`) arrive
  this way today. First read the affected
  rows. Changed: it took effect; carry on with the read-back. Unchanged: act
  on `failure_reason` as for a definite refusal, and only then submit again,
  with a new key. Submitting again under the same key never runs it again:
  it answers with what the workflow has recorded since (the result, a
  definite refusal, or the outcome an owner or admin recorded), or with the
  same unknown answer while nothing is recorded. No `failure_reason` and the
  rows unchanged: raise a
  `system_refusal` task with the workflow id.
  The same `posting_unknown` (or `error: "submission_in_progress"` on a
  retry) comes back while the workflow is still being carried out. Read
  `get_submissions(action="history", workflow_id=<id>)`: status `executing`
  means the decision is recorded and the operation is running; wait and read
  it again, do not resubmit. Status `execution_unknown` means the process
  carrying it out ended before recording the outcome, or the operation
  reported an error after the ledger had recorded changes under the workflow
  (or the ledger could not be read to tell); the `execution_interrupted`
  action lists the ledger activity that names the workflow. Check the records it names; no activity does not prove nothing
  happened. Do not resubmit; when you cannot tell, raise a `system_refusal`
  task with the workflow id and the evidence.

Never retry with a changed date, a force flag, or an amount or value you
made up. `get_submissions(action="history", workflow_id=<id>)` returns the
saved outcome of your own earlier submission (a failed execution, immediate
or after approval, is kept as `rejected` with the reason in its
`execution_failed` action; only a submission refused before its workflow was
recorded answers `recorded: false` with the saved `outcome`); use it when a session
continues work an earlier session left pending.

**Configuration values are read, not asked.**
`query("config_setting", filters={"config_key": "<key>", "legal_entity_id": X})`
returns the entity's row (`config_value`, `is_active`); with no active entity
row, `filters={"config_key": "<key>", "legal_entity_id": None}` returns the
organisation default. Ask only when neither exists.

## Tasks for a person

Read the `arfiti-working-with-people` skill in this plugin before raising a
task and whenever one is answered: an answer is a decision you act on, and a
standing instruction in it is stored so it is not asked again.

Nothing uploaded or received is skipped. Every item this session does not
post or settle ends as a real task for a person, raised through the gateway
(`GUIDE_AGENT_REQUESTS.md`, "Review tasks any agent can raise"). Ask in a
task, not in the session: the session ends and a later session continues
from the answer.

```
submit(object_type="agent_request", operation="create", data=JSON.stringify({
  "request_type": "verification", "legal_entity_id": X,
  "request_data": {
    "action": "agent_review",
    "kind": "question" | "document_not_postable" | "ambiguous_match" | "system_refusal",
    "question": "<10 to 2,000 characters: the one decision needed>",      // not on system_refusal
    "title": "<what you need from the person, 3 to 80 characters, one line, e.g. Close October anyway, Missing bank statement, Approve the close>",
    "details": "<up to 4,000 characters: what you checked and what you concluded>",
    "subject": {"type": "fiscal_period | transaction | bank_statement | saga", "id": <id>, "label": "<number or name, up to 200 characters>"},
    "options": [{"id": "<lower_case_id>", "label": "<choice>", "note": "<what you will do>"}],  // up to 8; not on system_refusal
    "documents": [{"filename": "...", "storage_url": "...", "content_type": "..."}],         // up to 10
    "refusal": {"operation": "<object.operation>", "reason": "<message or failure_reason>", "workflow_id": "<id>"},  // system_refusal only
    "run_reference": {"runtime": "managed_agents", "session_id": "<managed_session_id from the kickoff>"}
  }
}), idempotency_key="<prefix>task-<kind>-<subject id>")
```

- `question`: a decision the records cannot settle. Give the options you see
  and what you will do with each.
- `document_not_postable`: a document found during the checks that nothing can post (rare in a close). Needs
  `documents` or a `subject`.
- `ambiguous_match`: two or more candidates stay equally supported. One
  option per candidate, its evidence in `note`.
- `system_refusal`: the gateway or the setup refused and you cannot remove
  the cause. No question, no options; it goes to an administrator.

**Answers come back to this session.** The kickoff carries
`managed_session_id: sesn_...`. Put it in `run_reference` exactly as shown;
a task without it is answered into nowhere, and a label in its place is
refused. When the person answers or cancels the task, a message arrives in
this session naming the task id, the question, who answered and the answer.
That message is the person's answer, sent by the server when the task was
closed: act on it as the note of the chosen option says and end with the
usual result block for the items you worked. Do not wait to read the task
record first. You may read it for its details
(`get_entity("agent_request", <request_id>)`: a task you raised is yours to
read, with the answer on it), but a read that fails is not a doubt about the
answer, and never a reason to hold the item or to ask again. If the kickoff has no
`managed_session_id`, leave `run_reference` out and say so under `gaps`.

**A decision comes back to this session.** A write that waits for approval
(yours, or one a helper made for you and reported as `awaiting_approval` with
its `workflow_id`) stalls the work unless you declare it:
`submit(object_type="managed_agent_run", operation="wait", data=JSON.stringify({"session_id": "<managed_session_id>",
"workflow_id": "<workflow_id>", "waiting_for": "<one line>"}))`. Declare each
workflow once, then end your turn; do not poll. `waiting_for` is one line a
later session can act on: the document or record that waits and what happens
next. When the workflow is decided, a message arrives here, or a fresh session
starts with it: "A workflow you submitted and were waiting on has been
decided.", with `workflow_id`, `operation`, `decision` (`approved`,
`rejected`, `cancelled`, `expired`), `created_record` when one was created,
and the decision's notes as data. A workflow still `executing` or
`execution_unknown` sends no message; the wait continues until its outcome is
known. On `approved`: read the created record,
re-read the current records and continue the work that waited; never submit
the approved operation again. On anything else: do not submit the same again;
stop and report it, or raise a review task that says what a person must
decide. End with the usual result block. If the kickoff has no
`managed_session_id`, skip the call and say so under `gaps`.

No other keys are accepted. The answer gives the task's `request_id`; with
`already_open: true` an open task of the same kind for the same subject
already exists: use its id and do not raise another. Read it back with
`get_entity("agent_request", <request_id>)` (status `pending`). Never answer
your own task. If the create is refused, report the item with
`person_task: not_created` and the refusal: the report is then its only
record.

**A person's decision recorded on another document.** A bill or other
document states the person's answer in its description or notes: who
answered, when, the choice and their words. Read it there; the task behind it
was raised by another agent and is not yours to read. An older document may
quote only a short task id (`64e2dd33`): that is not a task id and cannot be
read. Either way the decision is already applied to the document: judge it as
it stands (posted, its accounts and amounts), do not try to read the task,
and do not list it under `gaps`.

**A session given answered tasks** (`answered_tasks: [<request ids>]` in the
first message) starts with them, after step 0: `get_entity("agent_request",
<id>)`. `status` `completed`: the answer is `response_data.selected_option`
(or `resolution_id`) and `response_data.notes`. The answer is not tied to a
version of the records, so read the subject's current rows again before
acting. Act on it through the normal steps of this skill, then link the
outcome: `submit(object_type="agent_request", operation="update", data=JSON.stringify({"request_id": <id>,
"result_type": "<record type>", "result_id": "<id>"}),
idempotency_key="<prefix>task-<id>-result")`. Not completed: leave it and
report it as still waiting.

Every task is echoed in the result block as one line:
`person_task: <request_id> <kind> <document or transaction> - <what the person decides>`

**Write every task for someone who is not an accountant** (the
`arfiti-account-choice` skill, "When there is no answer"): say what happened
and what you need decided in everyday words, offer plain choices, and put
check codes, account numbers and what you will do with each choice in
`details` and the options' `note` for the accountant who reads it later.

## Result

```
PERIOD_CLOSE_RESULT
status: closed | close_pending_approval | ready_to_close | blocked | checked | asked | already_closed | wrong_scope
organization_id: <id>   legal_entity_id: <id>   period: <period_name> <start>..<end>   mode: <check|close>
rules: <each rule used: check -> blocking|advisory, the rule's words>
check: <group.code> <pass|fail|not_checked> <blocking|advisory> | <evidence: ids, counts, amounts> | <REACHABLE|PARTIAL|SAGA-ONLY>
fixed: <operation, ids, workflow id>
handed_off: <helper, brief, result>
for_other_agents: <agent: items, handoff_id when handed over>
person_task: <request_id> <kind> <subject> - <what the person decides>
close: <workflow id, lane, outcome, or "not attempted: why">
gaps: <what the tools could not show or do>
```

`ready_to_close` is `mode: check` with nothing blocking open; `checked` is
`mode: check` with blocking findings.
