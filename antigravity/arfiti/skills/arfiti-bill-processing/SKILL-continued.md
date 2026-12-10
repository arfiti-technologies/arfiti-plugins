# arfiti-bill-processing, continued

The second part of `SKILL.md` in this folder. Links are relative to this folder.

## Step 8: validate, post, attach

1. `get_submissions(action="schema", object_type="transaction", operation="post")`
   once per session, to see this organisation's required fields.
2. Build the payload:

```
{
  "transaction_type_code": "AP_INVOICE",
  "legal_entity_id": X,
  "vendor_id": V,
  "transaction_date": "YYYY-MM-DD",
  "invoice_date": "YYYY-MM-DD",
  "due_date": "YYYY-MM-DD",
  "currency_code": "<document currency>",
  "reference_number": "<invoice number exactly as printed>",
  "description": "Invoice from <vendor name>",
  "lines": [
    {"description": "...", "quantity": "1", "amount": 100.00,
     "account_number": "<number>", "tax_code": "<code>", "is_tax_inclusive": false}
  ]
}
```

   Send `unit_price` only when quantity times unit price equals the amount.
   Do not send `metadata.bill_candidate`: it belonged to the removed built-in
   bill agent's reviewed-draft path and is refused.
3. `submit(object_type="transaction", operation="post", data=payload, validate_only=true)`. Fix what the
   errors name from the document and the records; if an error needs a fact you
   do not have, ask. Never "fix" by changing a value the document states.
4. `submit(object_type="transaction", operation="post", data=payload, idempotency_key="bill-<event>-post")`.
   - Executed: the result carries the transaction id. Go on.
   - Pending approval (`status: "pending"`, a `workflow_id`, no transaction id):
     that is the organisation's approval lane working, not a failure. Declare
     the wait ("A decision comes back to this session"), report it and stop;
     do not attach (there is no transaction yet). When the approval arrives,
     read the posted transaction and attach the document then.
   - Refused or unknown: follow "Refusals and unknown outcomes".
5. Read it back: `get_entity("transaction", <id>)`. Check vendor, dates,
   period, currency, total, each line's account and tax code. A difference from
   what you sent is reported.
6. Attach every source document you used:

```
submit(object_type="attachment", operation="create", data=JSON.stringify({
  "entity_type": "AP_INVOICE", "entity_id": <transaction id>,
  "legal_entity_id": X, "file_name": "<filename>",
  "storage_url": "<storage_url>", "content_type": "<content_type>",
  "storage_provider": "r2", "storage_key": "<storage_key>",
  "attachment_type": "INVOICE",
  "extracted_text": "<first 5000 characters of the read_attachment text, copied exactly>"
}), idempotency_key="bill-<event>-attach-<n>")
```

   `storage_provider` and `storage_key` come from the first message's
   attachment line. They tell the executor the file is already stored, so the
   record links our stored copy (`file_stored: true`); without them it is
   recorded as an external link with no stored copy. Send them only when the
   first message gives a `storage_key`. Copy `extracted_text` from the tool
   result without retyping; if you cannot, leave the field out.
   A failed attachment does not undo the posting; report it.

## Receipt for a company card charge

Every receipt for a company card charge, a till slip included, is posted as
a bill: the bill is the purchase's one document. One purchase has one bill:
a second document for a purchase that already has a bill posts nothing.

1. **Read the charge and its purchase.** `get_entity("card_transaction", C)`
   and, when the first message names one, `get_entity("card_purchase", P)`
   (its `bills`, `version`, `vendor_id`). Read the receipt (step 2).
2. **The purchase already has its bill.** For each entry in `bills` with
   `bill_status` posted, partial or paid, read `get_entity("transaction",
   <bill_id>)`: it counts only when its `transaction_type` is `AP_INVOICE`
   and `reversed_by_id` is empty (a credit note or a reversed bill is not the
   purchase's bill). When one counts: post
   nothing, attach nothing, raise no task. Report `status: duplicate` with
   that bill's id. The receipt stays filed on the charge; the platform marks
   it documented.
3. **The receipt does not belong to the charge.** It names another merchant
   or another amount (in the charge's currency, or the original-currency
   amount the charge converted), or a date that cannot be this purchase:
   post nothing; one `question` task with subject
   `{"type": "card_transaction", "id": C}` and the receipt in `documents`
   ("this receipt does not look like charge C: <what differs>"). An
   unreadable receipt is the same task.
4. **The bill came another way and is not linked yet** (a supplier invoice
   by the bills mailbox): after step 4 (the vendor), look for it.
   With a printed invoice number, the step 7 query; without one,
   `query("bill", filters={"legal_entity_id": X, "vendor_id": V})` and
   compare on your side: the same invoice date, total and currency, not
   reversed. Exactly one such bill: link it (step 6 of this section), post
   nothing. Several: an `ambiguous_match` task, one option per bill.
5. **Otherwise post the receipt as a bill**, steps 3 to 8 as for any
   invoice, with these differences:
   - `reference_number`: the number printed on the slip (invoice, receipt
     or transaction number) exactly as printed; when nothing is printed,
     `CARD-<C>`. The reference makes a second bill for the same charge and
     vendor a duplicate refusal at posting.
   - `invoice_date` and `transaction_date`: the slip's date (else the
     charge's); `due_date`: the invoice date (it was paid by card).
   - Accounts and tax codes: step 6, as for any bill. The bill carries the
     final account; the card posting's account is provisional.
   - Attach the receipt with its `storage_key` (the first message gives it).
6. **Link the bill to the purchase.** Read `get_entity("card_purchase", P)`
   again for its current `version`, then

```
submit(object_type="card_purchase", operation="manage", data=JSON.stringify({
  "legal_entity_id": X, "purchase_id": P, "expected_version": <version>,
  "action": "link_existing_bill", "bill_transaction_id": <bill id>,
  "reason": "Bill posted from the card receipt for charge C"
}), idempotency_key="bill-<event>-link")
```

   - A refusal that starts "The purchase already has bill": another bill
     got there first. Your bill is a second bill for one purchase: raise one
     `question` task naming both bills ("which bill is this purchase's?";
     the other is reversed by a person, or, when one charge pays both
     invoices, a finance person links yours with `additional_bill: true`,
     which an agent cannot) and report `duplicate`.
   - "Purchase changed" or "Evidence changed": read the purchase again and
     link once more with a new key.
   - A link that needs approval (the purchase's vendor differs from the
     bill's) comes back pending: that is the approval lane; report it.
   - The server groups the charge into its purchase when the receipt is
     submitted (or when the run starts), so the first message names one.
     Should it still say `card_purchase_id: none`, post nothing: the charge
     is not in this entity's card feed as the message claims; raise one
     `question` task and report it under `gaps`.
7. **Settlement is not yours.** Reconciliation matches the charge to the bill
   (`reconciliation.match` with the purchase) and the reclass clears the
   payable. A charge not posted yet is posted by the bank agent: the link
   asks it. Name the charge in `payment_seen`.

### Handing off to the master-data or configuration agent

Any agent may ask either roster member for help; each sees none of this
conversation, so the brief carries everything: `organization_id`,
`legal_entity_id`, the problem in one sentence, the evidence (ids, the text
you read, any refusal verbatim with its workflow id), the goal, and an
idempotency-key prefix (`<your prefix>-md-` or `<your prefix>-config-`).

- **Master data** (returns `MASTER_DATA_RESULT`): a vendor or customer that
  does not exist, a party you found twice and cannot tell apart, bank details
  that differ from the record. Brief: the party's details as printed and what
  you need (find, create, or check).
- **Configuration** (returns `CONFIGURATION_RESULT`): a gap in setup that
  blocks a write: no posting profile for a transaction type, a profile on an
  inactive account, no fiscal period, an account that cannot take the posting,
  a control account that is not controlled. Brief: the transaction type,
  accounts and profiles you read, the document ids.

What you may hand off: a cause a refusal names in its `message` or
`failure_reason` (for example "no posting profile for AP_REFUND", "the
account is inactive"), or a gap you can see in the records yourself (the
profile missing, the account inactive, the period absent, the party
missing). You may also ask the configuration agent to check named
preconditions of the failed operation read-only and to fix only a definite
gap it finds. You may not hand off "make this operation pass" or guess a
cause. Once the helper has closed the gap, submit again with a new key
("Refusals and unknown outcomes"); a refusal no helper can remove becomes a
`system_refusal` task.

Continue only after the helper reports `done` (or `found` / `created`) and its
read-back shows the gap closed; otherwise report the gap. One level only: the
helpers cannot delegate further.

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
  bank and card refusals arrive this way today. First read the affected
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
    "title": "<what you need from the person, 3 to 80 characters, one line, e.g. Need expense account, Review bank line, Choose the matching bill>",
    "details": "<up to 4,000 characters: what you checked and what you concluded>",
    "subject": {"type": "transaction | attachment", "id": <id>, "label": "<number or name, up to 200 characters>"},
    "options": [{"id": "<lower_case_id>", "label": "<choice>", "note": "<what you will do>"}],  // up to 8; not on system_refusal
    "documents": [{"filename": "...", "storage_url": "...", "content_type": "..."}],         // up to 10
    "refusal": {"operation": "<object.operation>", "reason": "<message or failure_reason>", "workflow_id": "<id>"},  // system_refusal only
    "run_reference": {"runtime": "managed_agents", "session_id": "<managed_session_id from the kickoff>"}
  }
}), idempotency_key="bill-<event>-task-<kind>-<subject id>")
```

- `question`: a decision the records cannot settle. Give the options you see
  and what you will do with each.
- `document_not_postable`: a document that is not something this skill
  posts (a credit note, a bare receipt, an unreadable file). Needs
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

**A session given answered tasks** (`answered_tasks: [<request ids>]` in the
first message) starts with them, after step 0: `get_entity("agent_request",
<id>)`. `status` `completed`: the answer is `response_data.selected_option`
(or `resolution_id`) and `response_data.notes`. The answer is not tied to a
version of the records, so read the subject's current rows again before
acting. Act on it through the normal steps of this skill, then link the
outcome: `submit(object_type="agent_request", operation="update", data=JSON.stringify({"request_id": <id>,
"result_type": "<record type>", "result_id": "<id>"}),
idempotency_key="bill-<event>-task-<id>-result")`. Not completed: leave it and
report it as still waiting.

Every task is echoed in the result block as one line:
`person_task: <request_id> <kind> <document or transaction> - <what the person decides>`

## Step 9: asking a person

Ask only when the answer cannot be found in the document, the records, the
rules, the configuration settings or through the master-data agent. Before
asking, list the sources you checked. Ask once, as a `question` task ("Tasks
for a person") holding everything in one question: the facts in `details`,
the two or three options you see as `options` with what you will do with
each in `note`, and the document in `documents`. Then end with `status:
asked` and the task id. A later session given the answered task continues
from step 1 with the answer; never ask it again.

Questions that are legitimately yours to ask (the review reasons): the document does not read clearly (below); the
document is not clearly an invoice; the buyer is another entity; the vendor is
ambiguous or contradicts the document; the tax treatment is not settled by
rules or history; lines and total do not tie and the text does not explain
it; a zero-total invoice; a line with no eligible account.

**Reads clearly** is this skill's own safety rule, not a client setting
(the document reader returns no confidence score, and the shipped
`confidence_threshold` is not the client's): post without a person only
when the seller's legal name, the invoice number, the invoice date, the
currency and the total are printed and legible, and the lines (with tax)
add up to the total or the document explains the difference. Anything less
is a question. Say in the result `safety_rule: skill - document read
clearly` (or what was unclear). A client rule may ask for more checks; it
cannot relax this one.

Not questions: anything a tool can answer, how to word the description, which
idempotency key to use, whether to post when everything is settled.

Every outcome that is neither `posted` nor `pending_approval` raises a task:
a question (`question`), a document that is not an invoice
(`document_not_postable`), a duplicate or a closed period (`question`: what
the person should do with the document), a refusal you cannot remove
(`system_refusal`). A pending approval already sits with a person in the
approval lane and needs no second task. Nothing ends without either a
posting or a task. The task page shows the question, options and documents.

## Step 10: report

End with exactly this block (one per bill document):

```
RESULT
status: posted | pending_approval | waiting_for_vendor | duplicate | period_closed | not_a_bill | asked | refused | failed | wrong_scope
organization_id: <id from get_organization>
agent_event_id: <id>
document: <filename>
vendor: <id> <name> (found | created | awaiting_approval)
transaction_id: <id or none>
workflow_id: <id or none>
total: <amount> <currency>  lines: <n>
accounts: <account per line>   tax_codes: <code per line>
attached: yes | no (<reason>)
questions_asked: <n> - <each question in one line>
person_task: <none when posted or pending approval; otherwise <request_id> <kind> - what the
  document is, why it was not posted, the decision needed; or not_created - <refusal>>
payment_seen: <a card or bank posting that looks like this bill's payment, with its id, or none;
  information for reconciliation only, never a reason not to post>
card_receipt: <for a card receipt: charge C purchase P - bill <id> posted and linked | linked existing
  bill <id> | purchase already has bill <id> | does not fit (task id) | link refused - <reason>; or none>
rules_used: <which rules or history settled the accounts and tax>
judged: <each choice you made by your own judgement (a classification), with the evidence; or none>
safety_rule: skill - document read clearly | <what was unclear>
due_date: <date and where it came from: document | vendor terms | client rule> | not_set - <why>
gaps: <anything the procedure needed that the MCP tools could not do>
config_issues: <setup problems you noticed that a person should fix (a tax code posting to an
  unexpected account, a vendor default that contradicts the document), or none; always fill
  this line>
```
