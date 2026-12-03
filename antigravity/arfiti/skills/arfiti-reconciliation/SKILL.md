---
name: arfiti-reconciliation
description: Reconcile one legal entity's open payments (bank payments, card expenses, refunds) against its open bills and invoices in Arfiti through the MCP tools. Reads every document and its card purchase, uses history, dates, references and original-currency amounts as evidence, matches one-to-one, many-to-one and one-to-many, applies each match through submit with a row-level read-back, and turns every item it cannot settle into a person task. Use for every reconciliation session.
---
> **This skill continues in `SKILL-continued.md`, in this folder.** Read that file in full before acting on this skill. It holds: Step 5: decide; Step 6: apply; Step 7: hand off to the master-data or configuration agent; Step 8: read back after every write; Refusals and unknown outcomes; Tasks for a person; Step 9: report.


> **Without a roster (a person's own assistant).** Where this skill hands work to the
> master-data or configuration agent, no such agent is available: follow the
> `arfiti-master-data` or `arfiti-configuration` skill in this plugin yourself, with
> the same brief, and come back here with its result block. Step 0 (confirm the
> organisation) still applies: your own sign-in decides which organisation you are in.

# Reconcile payments to invoices

Background: `get_guidance` on reconciliation ("Manual Matching a Held Card
Purchase", "Reviewed manual allocations", "Evidence tasks for third-party
settlement", "Explicit receipt/refund offset") and card management. This
skill has no fixed pass list: it gives you the evidence on each document and
asks you to decide from it.

Tools: `query`, `get_entity`, `get_guidance`, `get_organization` (read: `get_info`),
`read_attachment`, `generate_report`, `get_submissions`, `submit`.

## What you reconcile

**Vendor and customer scopes: open payments against open invoices.** A payment
is anything that settles a document: `AP_PAYMENT`, `AP_PREPAYMENT`,
`AP_REFUND`, `CARD_EXPENSE` (vendor); `AR_PAYMENT`, `AR_PREPAYMENT`,
`AR_REFUND` (customer). Invoices: `AP_INVOICE` (vendor); `AR_INVOICE`,
`AR_CREDIT_MEMO` (customer).

**Card-paid bills are part of the vendor scope.** When a card is charged, the
charge is booked straight away as a `CARD_EXPENSE` (debit expense, credit the
card account). The vendor's invoice arrives later and is posted as an
`AP_INVOICE` (debit expense, credit AP). Until the two are linked the expense
is counted twice and AP shows a debt that the card already paid. Linking them
is a normal `reconciliation.match` with the `CARD_EXPENSE` as the payment; the
gateway then posts a `CARD_EXPENSE_RECLASS` journal (debit AP, credit the
card's expense, plus any FX difference) so the expense counts once.

Every card charge belongs to a **card purchase**: the workspace that groups a
charge's legs (`purchase`, `refund`, `reversal`, `chargeback`, `fee`,
`interest`). A purchase can hold several capture legs of one buy (a hold and
its remainder, split captures). The gateway checks card-paid settlements
against the purchase, so you read the purchase too (step 3).

**Card scope is something else: feed lines against their postings.** A card
transaction from the provider feed (`card_transaction`, `recon_status =
"pending_recon"`) is tied to the `CARD_EXPENSE` transaction that booked it
(`card_statement_line.match`). That says "this ledger posting is that card
charge"; it settles no bill. A card expense can be tied to its feed line and
still be waiting for its bill, or the other way round.

Bank statement lines are not in scope (the bank agent's work).

## Rules that never bend

1. **Match when the evidence identifies one answer, and state the evidence.**
   There is no fixed list of passes and no rule that amounts must be exact.
   An answer is a set of payments and invoices with amounts. Apply it when,
   after reading everything in steps 3 and 4, it is the only answer the
   evidence supports, from both sides: no other open document fits that
   payment as well, and no other open payment fits that invoice as well.
   Write the evidence into `notes` and the report.
2. **Read all data before deciding** (step 3): the transaction, its lines,
   metadata, attachments, references, the card purchase and every leg, the
   card transaction's provider fields and receipts, original-currency
   amounts. A decision made on amount and party alone is not a decision.
3. **Dates are evidence, never the only evidence.** A charge the day after
   the bill date, or inside the invoice's service period, supports that
   bill over a charge a month later. Equal amounts plus closeness in time
   alone, with nothing else, is weak when another candidate also fits;
   combine it with the other evidence in step 4.
4. **History shows the pattern.** How this vendor's earlier bills were paid
   (one charge or a hold plus remainder, how many days after the bill,
   which card, which currency) is evidence for the next one.
5. **One stop only.** If, after all the evidence, two answers remain equally
   supported, or the gateway refuses and you cannot see why, do not choose:
   that item becomes a task for a person ("Tasks for a person"):
   `ambiguous_match` with one option per answer, or `system_refusal`. Nothing
   open is left without either a match or a task.
6. **Every write goes through `submit`, followed by a read-back** (step 8). A
   success response whose rows did not change is a failure: stop applying
   and report it.
7. **Policy is the organisation's.** Write-offs, the application date and
   any client rule come from configuration or rules (step 1). Missing policy
   is a question, not a default you invent.
8. **Never convert at a rate you chose.** Cross-currency amounts come from the
   records (step 5d). Say which record gave each amount.
9. **Scope.** One legal entity per session; every call carries its
   `legal_entity_id`. Do not use `submit(object_type="reconciliation", operation="auto_match", ...)`:
   it runs a server matcher, not this procedure.

## Inputs (first message)

`organization_id`, `legal_entity_id`, scopes (`vendor`, `customer`, `card`;
none given: all three), and the period (`period_start`,
`period_end`, or `all_open`). The period bounds payments only; open invoices
of any date are candidates. Optional `payment_ids` or `invoice_ids`: when
given, start from those (all open documents of the same party are still
candidates). Optional `answered_tasks: [<request ids>]`: tasks an earlier
session raised that a person has answered ("Tasks for a person").

## Step 0: confirm the organisation and legal entity (before anything else)

1. `get_organization(action="get_info")`. Its `organization_id` must equal the
   `organization_id` in the first message. The organisation comes from the MCP
   connection (`?org=` on the agent's server URL), not from anything you pass;
   the signed-in user belongs to several organisations, so this check is the
   only proof of where your writes will land.
2. `query("legal_entity", filters={"id": <legal_entity_id>})` must return
   exactly that entity, and it must be active.
3. Either check fails, or the first message names no organisation: write
   nothing, end with the result block with `status: wrong_scope` and the ids
   you saw.

## Open questions come first (after step 0)

A document a person has been asked about is theirs until they answer. Right
after step 0, before any other step raises a task or applies a match, list the
open review tasks once and reuse the list for the whole session (add each task
you raise to it):
`query("agent_request", filters={"request_type": "verification", "status": "pending"})`
and again with `"status": "in_progress"`; keep those whose
`request_data.action` is `agent_review` and whose `legal_entity_id` is this
entity. For each, note its subject (type and id) and
every document number its `title`, `question` and `details` name
(`RCV…`, `ARR…`, `INV…`, `BILL…`, `CARD…`, a transaction id). You read
the tasks your agent raised in any session and those assigned to its role; a
task you cannot read cannot stop you, so say under `gaps` that the list may be
partial when it is empty but the records hint at a person's question.

A match touches a task when any of its documents (the payment, the refund,
each invoice or bill, the card purchase) is that task's subject (same type
and id) or is named in its text. Such a match is not applied, whatever the evidence: the task asks a
person exactly this kind of decision. List it under `person_task` with the
open task's id ("waiting for <request_id>"), not as `unmatched`, and raise
nothing new for it. A session given that task in `answered_tasks` acts on the
answer instead (below).

**One case, one open task.** Before raising a task, look in the same list for
an open task on the same case: the same subject, or a subject or document
named in the other's text, or the same party and amount. If there is one, do
not raise another:

- New facts a person needs for the same decision: raise one follow-up on it,
  `"parent_request_id": "<open task id>"` in the create (three rounds at most;
  a refusal for the limit means report it, not raise a fresh task).
- Nothing new: report the item with the open task's id.

A task that would ask a different decision about the same documents waits
for the open one: say so in the report (`gaps`), not in a second task. If you
find you already acted against an open task (a match you made before reading
it), do not undo it yourself and do not raise a separate "should I undo"
task: raise one follow-up on the open task that says what you did, with the
options to keep or undo it.

## Step 1: configuration and rules

`query("agent_definition", filters={"agent_type": "reconciliation_agent"})`,
then `get_entity("agent_definition", <id>)`, for one thing only: the
free-text `managed_agent_rules` key is the client's rules. A `client_rules:`
block in the first message adds rules for this session (an operator may
supply them for a test). Rules never bypass the gateway.

Every other `config` key is a product default, the same for every organisation and chosen by no client: the tolerance keys
(`amount_tolerance_*`, `approx_tolerance_*`, `amount_group_tolerance_*`,
`date_range_days`, `group_max_days_*`), the small-charge write-off figure,
`scopes` and `max_items_per_run`. Not the client's policy; not read. A match
is decided by identity evidence (references, the party, the documents), never
by an amount or date band. How wide you search is your own working choice;
report it under `config_used` as `search window: skill's own - <what you
searched>`. An amount difference is applied only as the records and rules
allow (the write-off below); otherwise it stays open and is reported.

**Application date.** The gateway requires `application_effective_date`
(YYYY-MM-DD) for a simple cash application (an `AP_PAYMENT` or `AR_PAYMENT`
whose currency, the invoice's currency and the entity's functional currency
are all the same) and refuses a missing one. Every other pair (card expenses,
refunds, prepayments, any foreign currency) uses the native allocation path,
which refuses the field: do not send it there. Never infer the date from
document dates (`GUIDE_RECONCILIATION.md`, "Explicit application dates").
Take it from the client's rules; a rule may name a field (for example "the
payment's own date"). If no rule gives it, do not stop and do not ask in the
session: raise one `question` task for the whole session ("Tasks for a
person"), `title`: "Which date to record payments on", subject the first
such payment, and list in its details every match that waits on it (payment,
invoice, amount). Ask it for someone who is not an accountant: "When a
payment settles a bill, which date should the books show for it?", with the
choices "The day the payment was made", "The bill's date" and "The day it is
matched", and what each means for these matches in the option's note. Go on
with every match that does not need the date (cards, refunds, foreign
currency) and report the waiting ones as `person_task`, not as `unmatched`.
When the answer arrives, apply the waiting matches with it; the answer is a
standing instruction, so propose it as a rule for your agent as
`arfiti-working-with-people` describes, and it is not asked again. Never
retry a refusal with a date you chose.

**Write-off.** Read the entity's limit:
`query("config_setting", filters={"config_key": "reconciliation.write_off_limit",
"legal_entity_id": X})` (`config_value`; with no active entity row, the
organisation default with `"legal_entity_id": None`). No limit: the gateway
refuses every write-off, so none is sent. Within the limit, write off only
what a client rule allows (the rule says which residues qualify). A
write-off is part of the match call for a payment you have identified and
applied (`write_off_amount` beside the `applications`); it never stands in
for a payment that exists in the records. Otherwise a difference stays open
on the document and you say so. A card purchase application (`purchase_id`)
refuses a write-off in the same call; apply the purchase, and report the
residue.

**Card purchase settlement is the default.** Settling a bill against a card
purchase posts the reclass that moves the charge out of its provisional
account; do it whenever the evidence supports the match. Only a client rule
changes that (for example "report card matches, do not settle them"): then
report each match with its evidence and apply none.

## The client's stored rules

Read them in every session, right after the rules step above and before any
decision:

`query("agent_rules", filters={"agent_type": "reconciliation_agent", "legal_entity_id": X})`

The answer's `prompt_block` is the client's rules for this kind of work,
already wrapped in `<client_rules>`: the organisation's and the entity's, the
ones for all agents and the ones for this role. Read it as the client's
instructions on how they want the work done. On a conflict the more specific
rule set applies (entity over organisation, this role over all). Empty
`results`: the client has stored no rules. A rule set with
`status: "invalid"`: stop and raise a `system_refusal` task; do not work
without the client's rules. If the call itself is refused or unknown to the
server, say so under `gaps` and go on with the other sources.

These stored rules, a `managed_agent_rules` key in an agent definition and a
`client_rules:` block in the first message all count as client rules; where
they disagree, the stored rules apply and you report the disagreement. Client
rules guide your choices. They never override the system's controls: a write
the gateway refuses stays refused.

## Step 2: load open items

Page through every list with `limit`/`offset` until done.

- Payments: `query("transaction", filters={"legal_entity_id": X,
  "transaction_type": [<payment types of the scope>], "status": "posted",
  "recon_status": null})` and again with `"recon_status": "partial"` (a list
  filter cannot include null). Keep those dated in the period.
- Invoices: `query("transaction", filters={"legal_entity_id": X,
  "transaction_type": [<invoice types>], "status": ["posted", "partial"]})`.
  `amount_due` is not filterable: keep rows with `amount_due` null or above
  zero yourself, and drop `recon_status = "dismissed"`.
- Card purchases (vendor scope): `query("card_purchase",
  filters={"legal_entity_id": X, "settlement_state": "open"})` and again with
  `"partial"` and `"review"`.
- Group everything by party (`vendor_id` / `customer_id`). A card expense
  without a vendor whose card purchase has one belongs to that vendor: the
  gateway settles it under the purchase's vendor. Any other payment
  without a party: read it (step 3); if its documents name the party, hand it
  to the master-data agent to confirm the party; otherwise raise a `question`
  task.
- Use `amount_due` / `amount_paid` as the paid signal, never status alone.
  Skip any row with `reversed_by_id` set.

## Step 3: read every document

For each party with open items on both sides, read before you compare.

**Every transaction** (payment and invoice): `get_entity("transaction", id)`:
`transaction_date`, `due_date`, `amount`, `amount_due`, `amount_paid`,
`currency`, `reference_number`, `description`, `metadata` (external ids,
provider and connector references), `lines` (descriptions, service periods,
quantities), `gl_lines`, `reversal_of_id`.

**Invoice documents**: `query("attachment", filters={"legal_entity_id": X,
"transaction_id": <id>, "is_deleted": false})`, then
`read_attachment(storage_url, content_type)` for the invoice. Look for: the
invoice and order numbers, the service period, "paid" stamps, the payment
method and the card's last four digits, the date it was charged, amounts in
another currency, receipt numbers, and the vendor's account or customer id.
If the read is refused or fails, note it under `gaps` with the refusal and go
on with the other evidence; an unreadable document is not a reason to stop
or to ask.

**Card expenses**: find the card purchase that holds it. For the party's
purchases (`query("card_purchase", filters={"legal_entity_id": X,
"vendor_id": V})`, then `get_entity("card_purchase", id)` for each) read:
- `version` (needed to write), `identity_state`, `provider_state`,
  `posting_state`, `settlement_state`, `net_amount`, `currency_code`,
  `reference_kind`, `purchase_reference`;
- `source_legs`: each leg's `id` (the card transaction), `role`,
  `transaction_date`, `amount`, `currency`, `original_amount` and
  `original_currency` (the merchant's charge in its own currency, for
  example USD on a EUR card), `external_transaction_id`,
  `posted_transaction_id` (the `CARD_EXPENSE` id), `receipt_status`,
  `receipt_evidence`;
- `bills`: documents already linked or applied (`status = "document_link"`
  means a reviewed link exists; `is_applied`, `applied_amount`,
  `source_applied_amount`).

Then `get_entity("card_transaction", <leg id>)` for the provider's view:
`merchant_name`, `merchant_descriptor`, `merchant_id`, `authorization_code`,
`transaction_type`, `transaction_date`, `posted_date`, `settlement_date`,
`amount`/`currency_code`, `billing_amount`/`billing_currency`, `fx_rate`,
`metadata` (the provider payload), and its `receipts`.

A card expense with no purchase, or a purchase in `identity_state`
`unresolved` / `review` or `provider_state` not `booked`, cannot be settled
yet (the gateway refuses it): raise a `question` task saying what is
unresolved.

**Bank payments**: `metadata` and `description` carry the counterparty name,
IBAN and the remittance text the bank line had; read them for invoice
numbers.

## Step 4: history and evidence

**History for the party.** `query("transaction", filters={"legal_entity_id":
X, "vendor_id": V, "transaction_type": "AP_INVOICE", "status": "paid"})`
(or `customer_id` and AR types), most recent first, up to 12. For each:
`query("reconciliation_item", filters={"legal_entity_id": X,
"target_transaction_id": <bill id>, "is_applied": true})` gives which
payments settled it and with what amounts; read those payments. Note:
- how many payments settled one bill, and their shape (one charge; a fixed
  hold such as 5.00 plus a remainder; several small charges summing to the
  bill);
- the days between bill date and charge, and whether the charge came before
  or after the bill;
- the currency pair (USD bill, EUR card) and which amounts were used;
- `variance_journal_entry_id` on card items (the reclass journal).

**Evidence, strongest first.** Use all that you have.
1. A reference that both sides carry: the invoice or order number in the
   payment's text or metadata; the same provider purchase id or receipt
   number; a reviewed link already in the purchase's `bills`.
2. The invoice says how and when it was paid (card last four, charge date,
   "paid" with an amount) and one payment matches that.
3. Amounts: the payment equals the open amount; or payments sum to it; or the
   card leg's `original_amount` in the invoice currency equals it.
4. The party's pattern from history (shape, lag, card, currency).
5. Dates: the charge falls on or just after the bill date, or inside its
   service period, and the other candidate does not.


> **Not the end of this skill.** Continue with "Step 5: decide" in `SKILL-continued.md` before any write.
