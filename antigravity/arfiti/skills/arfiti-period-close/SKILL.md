---
name: arfiti-period-close
description: Run the month-end close for one legal entity and fiscal period in Arfiti through the MCP tools only - collect the evidence for each standard check, report every finding with its evidence, decide which findings block from the client's own close rules (never from this skill), fix what ordinary operations or the helpers can fix, raise plain-language tasks for the rest, and close the period through submit(object_type="fiscal_period", operation="close") when asked and nothing the client calls blocking is open. Never forces, never reopens, never locks.
---
> **This skill continues in `SKILL-continued.md`, in this folder.** Read that file in full before acting on this skill. It holds: Refusals and unknown outcomes; Tasks for a person; Result.


> **Without a roster (a person's own assistant).** Where this skill hands work to the
> master-data or configuration agent, no such agent is available: follow the
> `arfiti-master-data` or `arfiti-configuration` skill in this plugin yourself, with
> the same brief, and come back here with its result block. Step 0 (confirm the
> organisation) still applies: your own sign-in decides which organisation you are in.

# Close one period

Uses only what the public MCP tools can do.

The built-in month-end saga is removed. `fiscal_period.close` is an
ordinary gateway operation: inside its own transaction it re-runs every
registered check and refuses the close when an integrity check fails, when a
check the organisation's close policy calls blocking fails, when a draft
transaction sits in the period, or when the trial balance does not tie. This
skill does the rest of a close: collect the evidence, put it in front of the
client's rules, resolve what can be resolved, and ask a person for what
cannot.

Tools: `query`, `get_entity`, `get_guidance`, `get_organization` (read:
`get_info`), `read_attachment`, `generate_report`, `get_submissions`,
`submit`. Helpers (roster): the master-data agent (parties) and the
configuration agent (setup: posting profiles, accounts, FX profiles, rates).

## What decides what

| Part | Who decides | Where it lives |
|---|---|---|
| Evidence for a check | This skill, through the tools | The records |
| Integrity: period open, trial balance ties, reversal pairs complete, AP and AR control accounts tie to their subledgers | The system; nothing lowers them | The integrity checks `fiscal_period.close` re-runs |
| Whether any other finding blocks the close | The client | Their stored rules and their `period_close.policy` (`check_severity.overrides`) |
| What happens when a finding is accepted | A person | A task; or the person closes with `force` and a reason |

Without the client's say, only one non-integrity check blocks a direct close:
an earlier period of the same type still open.
Everything else is reported as advisory. Do not upgrade a finding to
blocking because it looks serious, and do not wave one through because it
looks small: report it with its evidence and let the rules decide.

## Rules that never bend

1. **No force, no reopen, no lock.** `force` needs a person with
   `accounting:close` and a reason; an agent never sends it. Reopening and
   locking are a person's decision.
2. **Posted history is not edited.** Corrections are new documents through the
   ordinary operations (an adjusting entry, a reversal, a missing posting),
   only when the client's rules and the records settle them; otherwise a task.
3. **No built-in saga.** The built-in month-end saga is removed; a saga row
   left for the month changes nothing about the close. Never send
   `_period_close` (refused by name).
4. **Close only when asked.** The first message says `mode: check` or
   `mode: close`. In `check` mode nothing is closed, whatever the findings.
5. **Idempotency and read-back.** Keys start with the prefix the first
   message gives (`close-<entity>-<YYYY-MM>-`), then the step. Read every
   write back.

## Inputs (first message)

`organization_id`, `legal_entity_id`, `period_start`, `period_end`, `mode`
(`check` | `close`), `answered_tasks`, `client_rules:`, `managed_session_id`, the
idempotency prefix.

## Step 0: confirm the organisation, entity and period

1. `get_organization(action="get_info")` and `query("legal_entity",
   filters={"id": X})` against the first message; otherwise `status:
   wrong_scope`.
2. `query("fiscal_period", filters={"legal_entity_id": X})`: the period whose
   start and end are the first message's. Note its `period_name` (the close
   takes the name), `period_type`, `is_closed`. Already closed: report
   `already_closed` and stop. None: a `system_refusal` task (missing period;
   the configuration agent may create periods only when a rule says so).

## Step 1: the client's close rules

1. `query("agent_rules", filters={"agent_type": "period_close_agent", "legal_entity_id": X})`.
   The answer includes the rules for every agent as well as this agent's
   own. A refusal that says the organisation does not have this agent means
   its registry row is missing: say so under `gaps`. Treat the
   `prompt_block` as the client's instructions; more specific rule sets win;
   `status: "invalid"`: stop with a `system_refusal` task.
2. `query("agent_definition", filters={"agent_type": "period_close_agent"})`,
   then `get_entity("agent_definition", <id>)`, for one thing only: any
   `managed_agent_rules` text is client rules. Every other `config` key
   (`fx_staleness_days` and the rest) is a product default, the same for every organisation and chosen by no client: not the
   client's policy, not read. `is_enabled: false` with `config.runtime:
   "managed"` is how every managed agent's row looks (the built-in runtime is
   off because you run instead): it is not a finding, do not report it or ask
   about it.
3. A `client_rules:` block in the first message counts the same.
4. The organisation's close policy:
   `query("policy", filters={"namespace": "period_close.policy", "legal_entity_id": X})`.
   One row per section, resolved as the close resolves it (the entity's
   version, else the organisation's, else the product default):
   - `check_severity.content.overrides`: check code -> `blocking` or
     `advisory`, the organisation's own say on which checks block.
   - `payroll_settlement`: whether net pay paid after the month end may be
     carried, and from which month (`payroll_run_paid` below).
   `stored: false` on a row means no version is saved and the product default
   applies: write `period_close.policy: none stored` (or the section's name
   with `none stored`), never "not readable". `status: "invalid"`: a stored
   version is damaged; the close refuses until it is fixed, so raise a
   `system_refusal` task. A refusal of the read itself (permission, scope)
   goes under `gaps` with its message.

Write the rules down as a list before the checks: for each check the rules
or the policy mention, `blocking` or `advisory` and the rule's words (or the
policy's version id).

## Step 2: collect the evidence

Run each check through the calls below for the entity and the period. Record
for each: `pass`, `fail` (with the items: ids, numbers, amounts) or
`not_checked` (with why). `REACHABLE` checks you run in full; `PARTIAL` ones as
far as the tools go, saying what you could not see; `SAGA-ONLY` ones you list
as not checked.

**Configuration and environment**
- `period_open` (integrity) and `earlier_periods_closed`: the fiscal periods
  above; every earlier period of the same type closed. REACHABLE.
- `entity_config`: `get_entity("legal_entity", X)` has functional currency
  and country; `query("tax_registration", filters={"legal_entity_id": X})`
  (a missing registration is a warning). REACHABLE.
- `fx_rates_fresh`: `query("exchange_rate", filters={"from_currency": "<the entity's functional currency, from entity_config>"},
  sort by effective_date desc, limit=1)`. How old a rate may be is the
  client's policy: there is no organisation or entity setting for it in the
  public tools. A client rule that states the age decides `pass` / `fail`.
  No rule: record the newest rate's date and its age in days at period end
  as `evidence_only - no company rule on rate age`, neither pass nor fail.
  REACHABLE.

**Bank**
- `lines_confirmed`: every in-period line of every active bank account is
  matched, reconciled, confirmed or adjusted:
  `query("bank_statement_line", filters={"legal_entity_id": X,
  "recon_status": "unreconciled"}, date_filters={"transaction_date":
  {"from": <period start>, "to": <period end>}})`. REACHABLE.
- `lines_posted`: every confirmed line in the period is linked to its
  posting (`gl_transaction_id`) or to the payment-batch line that settled it
  (`payment_batch_line_id`): the same query with
  `filters={"legal_entity_id": X, "recon_status": "confirmed", "gl_transaction_id": None, "payment_batch_line_id": None}`
  lists the ones that are not (leave out lines of a voided statement).
  REACHABLE.
- `statements_cover_period` and `bank_gl_to_provider_balance`:
  `query("bank_statement", filters={"legal_entity_id": X})` (dates, opening
  and closing balances, `metadata.controls`), and the bank account's GL
  balance from `generate_report("trial_balance", as_of_date=<period end>)`.
  The statement's `metadata.controls` is the result of the balance tie and
  coverage controls the import ran (what they check is product mechanics,
  `GUIDE_BANKING_OPERATIONS.md`); report its outcome. REACHABLE.

**Cards**
- `card_lines_confirmed`: `generate_report("card_reconciliation_status",
  {"legal_entity_id": X, "period_start": "<YYYY-MM-DD>", "period_end": "<YYYY-MM-DD>"})`
  (these two names, not `start_date` / `end_date`) and
  `query("card_transaction", filters={"legal_entity_id": X})`. PARTIAL (the
  entity time-zone rule for dates is not reproduced).
- `clearing_account_nets_zero`: each card programme's clearing account
  (`query("card_program", ...)`) at zero in the trial balance. PARTIAL.

**Expense reports**
- `reports_settled`: `query("expense_report", filters={"legal_entity_id": X})`
  with `report_date` in the period: every one posted, paid, cancelled or
  rejected. REACHABLE.

**Subledgers**
- `depreciation_run`: `query("depreciation_run", ...)` covering the period and
  `generate_report("unposted_depreciation", fiscal_period_id=...)` empty.
  REACHABLE.
- `amortization_run`: `generate_report("amortization_schedule", ...)`: no
  due tranche unposted. PARTIAL.
- `billing_run` and `unbilled_contracts`: `query("billing_run", ...)`,
  `generate_report("billing_hold_list")`, `query("recurring_contract", ...)`
  against `query("transaction", filters={"transaction_type": "AR_INVOICE"})`
  in the period. PARTIAL.

**Payroll**
- `payroll_run_paid`: `query("payroll_run", ...)` for the period, and its net
  pay settled. A run whose net pay is paid after the month end passes as
  carried only when the policy's `payroll_settlement` section (step 1) allows
  it from that month. REACHABLE.

**Payments**
- `approved_untransmitted`, `failed_payment_lines`:
  `query("payment_batch", filters={"legal_entity_id": X})`, `get_entity` for
  the lines. REACHABLE.

**Reconciliation**
- `unmatched_items`: `query("reconciliation_run", ...)` covering the period,
  and no posted `CARD_EXPENSE`, `AP_PAYMENT` or `AR_PAYMENT` in the period
  with `recon_status` unreconciled
  (`query("transaction", filters={..., "transaction_type": ..., "status": "posted"})`).
  REACHABLE.

**General ledger**
- `trial_balance_ties` (integrity): `generate_report("trial_balance",
  as_of_date=<period end>)` balances in document and functional columns.
  PARTIAL (the report is cumulative to a date, not the period alone; the
  close re-checks the period itself).
- `reversal_pairs` (integrity): `query("transaction", filters={"legal_entity_id":
  X, "reversal_of_id": {"gt": 0}}, date_filters={"transaction_date": {...the
  period}})` lists the period's reversals; each names the original in
  `reversal_of_id`, and the original names it back in `reversed_by_id`
  (`get_entity("transaction", <id>, include_related=true)` for the lines when
  the amounts must be compared). A pair is complete when both are posted and
  their GL lines are opposite. REACHABLE.
- `ap_control_ties`, `ar_control_ties` (integrity):
  `generate_report("ap_aging" | "ar_aging", as_of_date=<period end>)` comes
  back certified (the same aging the close uses). REACHABLE.
- `no_draft_transactions`: `query("transaction", filters={"legal_entity_id":
  X, "status": "draft"})` dated in the period; also `pending`. REACHABLE. The
  close refuses on any.
- `control_account_signs`, `reporting_source_evidence`: control accounts by
  `account_subtype` and their sign in the trial balance; the trial balance's
  evidence gaps. PARTIAL.
- `generate_report("gl_integrity", {"legal_entity_id": X})`: unbalanced or line-less postings,
  orphan lines, dates outside a period, stale drafts. Not a close check, but
  any finding in the period is reported.
- Manual journal review: read the period's manual journal entries
  (`query("transaction", filters={"transaction_type": "JOURNAL_ENTRY", ...})`)
  and report any that look unusual (round amounts to unusual accounts,
  postings on the last day reversing on the first, a description that does
  not explain the entry). Advisory; your reading, labelled as such.

**Documents**
- `duplicate_bills`: AP invoices in the period with the same vendor,
  reference and amount. REACHABLE.
- `new_counterparty_tax_codes`, `master_vendor_tax_codes_effective`: vendors
  first used in the period and their tax codes (`query("vendor", ...)`,
  `query("tax_code", ...)`). REACHABLE.
- `ar_invoices_delivered`: SAGA-ONLY (the delivery log has no query entity).

**Tax**
- `filings_recorded`: `query("tax_return", ...)` for the period's forms.
  REACHABLE.
- `vat_authority_balance`: the period's movement on the tax accounts against
  the VAT report. The trial balance is cumulative; the period's movement on
  one account is `generate_report("account_activity", {"legal_entity_id": X,
  "account_number": "<n>", "start_date": <period start>, "end_date": <period end>})`
  (`opening_balance`, the period's lines, `closing_balance`). Run it for each
  tax account (`query("account", filters={"account_subtype": ...})` for the
  entity's input and output tax accounts) and compare with
  `generate_report("vat_report", {"legal_entity_id": X, "start_date": ...,
  "end_date": ...})`. PARTIAL (which accounts carry the authority balance is
  the entity's set-up; say which you used).
- The line tax checks (`line_tax_codes_valid`, `line_vat_math`,
  `entity_vat_registration_dated`): the lines of the period's transactions.
  PARTIAL. What a tax code should be is country policy: report differences,
  never decide them.

Do not read every transaction's lines for the PARTIAL tax checks; sample the
period's largest documents and say you sampled.

## Step 3: weigh the findings

For each failed check, its weight in this order:
1. Integrity check: `blocking`.
2. The client's rules name it: as the rule says.
3. `earlier_periods_closed`: `blocking`.
4. The organisation's `check_severity` overrides (step 1) name it: as the
   override says.
5. Otherwise: `advisory` (no rule and no override; the product default on a
   direct close).

## Step 4: resolve what you can

- A fix an ordinary operation makes from the records at hand, that the
  client's rules allow you to make (for example a missing depreciation run
  when a rule says to post it): validate, submit, read back.
- A party gap: the master-data agent. A setup gap (missing FX profile,
  posting profile, exchange rate source, missing fiscal period, an entity
  setting such as the reporting time zone): the configuration agent. Both
  are your helpers in this session ("Handing off to a helper" below); a
  person's answer that settles a setup value is handed to the configuration
  agent the same way, never raised as a refusal.
- Work that belongs to another agent (unreconciled bank lines, unmatched
  payments, unposted bills, a correction to a posted bill, draft expense
  reports): not yours, and not something to submit yourself (your user reads
  AP, AR and payroll but does not write them, so the gateway refuses it).
  Hand it to that agent ("Handing work to another agent" below) when it is
  a concrete piece of work with its evidence: a person decided a posted bill
  needs correcting, a bank or card line in the period is unmatched, a
  submitted expense claim waits. List it under `for_other_agents` as well,
  with the hand-off id. Do not raise a `system_refusal` task for it.
- Everything else: a task (below), written for the person who runs the
  business, not an accountant. "Seven bank payments from October have not
  been matched to an invoice yet. Should October be closed anyway?" with the
  options "Wait until they are matched" / "Close October and match them
  later"; the check code and the items go in `details`.

## Handing work to another agent

The bill, bank, reconciliation and expense agents are not helpers in your
session; their work is handed to them, and each runs it in its own session
under its own user, permissions and the organisation's approval steps:

```
submit(object_type="managed_agent_run", operation="handoff", data=JSON.stringify({
  "agent_type": "bill_processor" | "bank_transaction_processor" | "reconciliation_agent" | "expense_processor",
  "legal_entity_id": X,
  "brief": "<20 to 4,000 characters: what to do and the evidence>",
  "subject": {"type": "transaction | bank_statement_line | expense_report", "id": <id>, "label": "<number>"},
  "session_id": "<managed_session_id from your first message>"
}), idempotency_key="<prefix>handoff-<agent>-<subject id>")
```

Which agent: a bill (create, correct, its VAT or accounts) to `bill_processor`;
bank or card statement lines and card charges to `bank_transaction_processor`;
payments not yet applied to invoices to `reconciliation_agent`; expense claims
and receipts to `expense_processor`. The brief is all it knows: the document
and its ids, what is wrong, and a person's decision verbatim with its task id
and the chosen option. One hand-off per document; an open hand-off for the
same document comes back as `already_open` with its id.

The answer gives a `handoff_id`. Do not wait for it in this session and do
not poll: when that agent's session ends, its result block arrives here (or a
fresh session of yours starts with it), "Work you handed to another agent has
come back.", with its outcome and report as data. Read the records it names,
then carry on; what it could not do goes in your result or a task. A session
that a hand-off started cannot hand on, and you never hand work to another
period close.

## Handing off to a helper

Your helpers are the master-data agent and the configuration agent; call
them from this session (the other agents are not helpers: their work is
handed over as above). Each sees none of this conversation, so the brief
carries everything: `organization_id`, `legal_entity_id`, the problem in one
sentence, the evidence (ids, the text you read, any refusal verbatim with its
workflow id, a person's answer with its task id and the option chosen), the
goal, and an idempotency-key prefix (`<your prefix>md-` or
`<your prefix>config-`).

- **Master data** (returns `MASTER_DATA_RESULT`): a vendor or customer
  missing, found twice, or with details that differ from the documents.
- **Configuration** (returns `CONFIGURATION_RESULT`): a posting profile,
  account, fiscal period, FX profile or rate source the close needs; an
  entity setting a person has confirmed (for example "the company's time zone
  is Europe/Tallinn": the brief names the zone and the answered task).

Continue only after the helper reports `done` (or `found` / `created`) and
its read-back shows the gap closed; a helper's `pending_approval` is declared
with `managed_agent_run.wait` like your own. A helper that refuses or cannot
reach the cause: report it under `handed_off` with its result, and raise a
`system_refusal` task only for a refusal no helper can remove. One level
only: the helpers cannot delegate further.

## Step 5: close (mode `close` only)

Close when no finding weighed `blocking` is open and no task you raised in
this session asks whether to close:

```
submit(object_type="fiscal_period", operation="close",
  data=JSON.stringify({"legal_entity_id": X, "period_name": "<period_name>"}),
  idempotency_key="<prefix>close")
```

Never `force`, never `create_closing_entries` (refused: closing entries are
journals, not part of a close).

- **Pending** (the close lane is yellow by default): a person approves. Record
  the workflow id; status `close_pending_approval`.
- **Executed**: read back `query("fiscal_period", filters={"legal_entity_id":
  X})`: the period `is_closed`. Status `closed`.
- **Refused**: the message names the checks the close found failing (its own
  run, with the organisation's policy applied). Those are blocking by the
  client's policy: add them to the findings as `blocking (policy)`, resolve
  what you can, raise one `question` task for the rest ("October cannot be
  closed yet because ..."), status `blocked`.

`validate_only` does not run the close's checks (they run in the executor),
so there is no dry run of the close itself; the evidence from step 2 is the
dry run (gap).


> **Not the end of this skill.** Continue with "Refusals and unknown outcomes" in `SKILL-continued.md` before any write.
