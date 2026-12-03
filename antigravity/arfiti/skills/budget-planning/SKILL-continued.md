# budget-planning, continued

The second part of `SKILL.md` in this folder. Links are relative to this folder.

## Error Handling

Every write is checked before anything is saved; a refusal lists every reason
(`Line N: ...` for `bulk_upsert`) and nothing is written, so fix and resend:

- **"account ... is not an active posting account"**: check the chart of accounts (`query("account", query="XXXX")`); header and inactive accounts cannot carry budget amounts.
- **"Cannot modify budget in locked/archived/approved status"**: create a new forecast version instead.
- **"repeats the account, period and scope of line N"** or **"budget line N already has this account, period and scope"**: one line per account, period and scope; use `bulk_upsert` (it updates an existing line) or `budget_line.update`.
- **"period_sequence N is not a period of this ... version"**: 1 for annual, 1-4 quarterly, 1-12 monthly, or the version's custom period numbers.
- **"currency ... differs from the version currency"**: every line uses the version's currency.
- **"Dimension ... is unknown, inactive, ineligible"**: use dimension codes discovered with `query("dimension_value", ...)`.
- **"customer_id / vendor_id / project_id ... is not a ... of legal entity"**: the party or project must exist for the version's entity.
- **"Extra inputs are not permitted"**: the field is not part of the operation (for example `copy_from_version_id`); see `references/submission-format.md`.
- **"No prior year data"**: build from scratch with manual amounts instead of growth-based.
- **One version per entity, year and scenario**: every version that is not archived (draft, submitted, approved or locked) holds the place for its entity, fiscal year and scenario, so a second `budget_version.create` for the same three is refused by the database, and the receipt may say only that the outcome is unknown. Before creating, `query("budget_version", filters={"legal_entity_id": ..., "fiscal_year": ..., "scenario": ...})` and tell the user which version holds the place. To replace it, archive that version first (a locked one can be archived; deleting it is a separate choice), or use another scenario.
- **A submission is pending approval or its outcome is uncertain** (pending, `posting_unknown`, `workflow_result_unavailable`): do not resend it under a new idempotency key. Check what happened, in this order:
  1. `get_submissions` for the submission: its status and history say whether it was applied, refused or is still waiting. A workflow that is `executing` is still being carried out; one that is `execution_unknown` stopped before its outcome was recorded, or reported an error after the ledger had recorded changes under it (or the ledger could not be read to tell), and its `execution_interrupted` action lists the ledger activity found. Neither is a reason to resend.
  2. Read the record itself (`query("budget_version", ...)` or the version's lines) on the scope you meant to write.
  3. If it is still waiting or unclear, wait and retry with the **same** idempotency key; a replay never writes twice: it returns what the workflow has recorded since (the result, a refusal, or the outcome an owner or admin recorded), or the first answer while nothing is recorded.
  4. Use a new key only once history shows the first attempt was refused (status `rejected` with an `execution_failed` action, or `recorded: false`) **and** the read-back shows nothing was saved; fix the cause first (for example the version-per-scenario rule above).
