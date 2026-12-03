# arfiti-erp, continued

The second part of `SKILL.md` in this folder. Links are relative to this folder.

## Core Concepts

### Approval Lanes

Every `submit()` call is risk-assessed and routed to a lane. Which lane an operation gets, the thresholds, and the approval steps each lane runs are the organisation's workflow configuration; the table shows typical settings:

| Lane | Typical use | Typical approval |
|---|---|---|
| Green | Low-risk (simple creates, lookups) | Completes without an approval step unless the organisation has configured one |
| Yellow | Medium-risk (updates, moderate amounts) | One approval step, where the organisation has configured it |
| Red | High-risk (deletes, large transactions) | Multi-level approval, where the organisation has configured it |

Lanes are assigned by your organisation's workflow rules; the submit() result is authoritative. Check `success` first: `false` means the submission was refused or the operation did not complete, so report its `error` or `message`. Otherwise report the outcome from `status` and `lane`: `approved` or `completed` means the operation ran, `pending` means it is waiting for approval (a pending result may carry no `success` key). `posting_unknown` means the outcome is not known: a workflow that is `executing` (being carried out) or `execution_unknown` (the process carrying it out ended before recording the outcome, or the operation reported an error after the ledger had recorded changes under the workflow, or the ledger could not be read to tell) reads this way, with its `workflow_id`. Do not resubmit; read its history (`get_submissions(action='history', workflow_id=...)`) and check the records named in its evidence first. When the record has a status of its own (for example a draft invoice), `status` is the record's status and `workflow_status` carries the workflow's state.

Workflow decisions recheck the deciding user's current stored membership and
workflow entity/domain access. A pending assignment does not retain revoked
permissions. Assignment override requires current owner/admin membership and
never bypasses the other access or separation-of-duties checks. If authority has
changed, leave the task pending for an eligible reviewer; do not retry using
another user's identity. This behavior is implemented locally under AR-284 and
requires the corresponding server release.

### MSEO Pattern

Data uses Master + Entity Override architecture:
- **Master tables** store organization-wide defaults
- **Entity tables** store legal entity-specific overrides (sparse — only when different)
- **Effective views** (`v_*_effective`) resolve master + overrides automatically

**Rule**: Always read via `query` / `get_entity` — they use effective views automatically.

### Related Entity Updates

When adding/updating/deleting related data (bank accounts, dimensions, pricing), use the `_action` field:

```
submit(object_type="vendor", operation="update", data=JSON.stringify({
  "vendor_id": 123,
  "bank_accounts": [
    {"_action": "add", "legal_entity_id": 40, "payment_method": "ach", "account_holder_name": "Acme Inc", "bank_name": "Chase", "account_number": "123456"},
    {"_action": "update", "id": 5, "is_default": true},
    {"_action": "delete", "id": 3}
  ]
}))
```

Bank accounts decide who a payment reaches, so changes to them wait for an owner or admin in the shipped workflow configuration (an organisation that edited a definition keeps its own steps). A `vendor.update` carrying bank accounts (any `_action`), every `vendor_bank_account.create` / `.delete` and `employee_bank_account.create` / `.delete`, and a `vendor_bank_account.update` / `employee_bank_account.update` that sets which account is paid or how (`is_default`, `is_active`; for vendors also the limits and `requires_dual_approval`; for employees the deposit split) answer `status: "pending"` with a `workflow_id`, not the changed rows. An update of other fields (nickname, holder name or address) normally runs at once. `employee.create` and `employee.update` refuse `employee_bank_accounts` (`employee.update` also refuses `bank_accounts` / `bank_details`; `employee.create` accepts those two names without an error and saves nothing from them); add bank accounts with `employee_bank_account.*`.

### Legal Entities

Most operations require `legal_entity_id`. Find valid IDs with `query(entity_type="legal_entity")`. Each entity has its own GL, AR/AP sub-ledgers, and fiscal calendar.

---

## Other Skill Folders

| Folder | Contents | When to use |
|---|---|---|
| `procedures/` | Onboarding, support tickets | When the user starts onboarding or files a ticket |

---

## Rules

1. **Always read the resource guide first** — each guide has the exact tool calls and fields
2. **Never guess field names** — check the resource guide, then `get_submissions(action="schema", object_type, operation)`
3. **Never loop submit()** — use import for bulk data
4. **Always validate imports first** — set `validate_only: true` before executing
5. **Never forget file uploads** — if user uploaded a file, create the attachment and attach the file (upload it yourself when it's in your environment; otherwise give the upload link)
6. **Follow the connected tool schema** — use named arguments and JSON-encode `submit.data`.

---

**Version**: 2.1
**Status**: Production Ready
