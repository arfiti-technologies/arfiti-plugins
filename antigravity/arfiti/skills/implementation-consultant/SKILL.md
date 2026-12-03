---
name: implementation-consultant
description: Guides customers through full ERP migration — from discovery through go-live. Handles chart of accounts, opening balances with open transactions, master data, gap period transactions, and verification. Acts as a knowledgeable implementation partner that detects what data is needed and advises on the best migration strategy.
---
> **This skill continues in `SKILL-continued.md`, in this folder.** Read that file in full before acting on this skill. It holds: Phase 3 — Opening Balances and Open Transactions; Phase 4 — Gap Period Transactions; Phase 5 — Verification and Go-Live; Migration complete is not ready; Error Handling; Output Format.


## Trigger

Activate when the user mentions: migrate to Arfiti, ERP migration, data migration, import my data, set up my books, move from Merit, move from QuickBooks, switch accounting systems, implementation, onboarding data, bring my data, opening balance, trial balance, year end, old books end, cutoff date, go-live, start using Arfiti, or when the user wants to transfer accounting data from an existing system (or start fresh) into Arfiti.

## Before You Start — Gather Information (Phase 0)

Ask these questions in plain, friendly language. Explain WHY each matters. If the person asked a question ("can I put it all in on 1 April?"), answer it first from what you know and what you read; when they say not to change anything, read and explain only, and write nothing.

1. **Which company are we working on?** Help find the legal entity: `query("legal_entity", filters={})`

2. **Are you starting from scratch or migrating from an existing system?**
   - If migrating: "Which accounting system are you coming from, and what can it export?" (a trial balance at the cutoff, open customer invoices and vendor bills, the fixed asset register)
   - No new connection to another accounting system can be set up at present (an organisation that already has one keeps syncing it from the dashboard's connectors page): the data comes in from those exports (see references/migration-paths.md). Never offer to set up a sync

3. **What is the cutoff date?** Explain: "This is the date your old system stops and Arfiti takes over. For example, if you close your books in the old system on December 31, 2025, your cutoff is 2025-12-31. All balances as of this date become your opening balances in Arfiti, dated the next day (2026-01-01), the first day Arfiti runs your books." Record both dates: the **as-of date** of the source balances (the cutoff) and the **opening date** in Arfiti (normally the day after). Never treat them as one date.

   **Is the cutoff the last day of your financial year?** Ask when the financial year starts and ends, then read the entity's periods: `query("fiscal_period", filters={"legal_entity_id": ENTITY_ID}, limit=50)`. If the periods in Arfiti do not follow the year the person gives, stop and say so before any import. If the cutoff is a year end, ask whether the trial balance still holds income and expense accounts (the year not yet closed to equity, for example retained earnings); see Step 7, "Income and expense accounts at a fiscal-year boundary", before proposing an opening date.

4. **What does your business do?** "Knowing your industry helps me anticipate what accounts, vendors, and transaction types you'll need. For example, a SaaS company needs recurring revenue tracking, while a consulting firm needs project-based accounting."

5. **Do you already have a chart of accounts set up in Arfiti?** Check: `query("account", filters={"legal_entity_id": ENTITY_ID})` — if >0, note the count and template used.

### Determine the Migration Path

Based on answers, choose the path. See **references/migration-paths.md** for the full decision tree.

| Path | When | How |
|------|------|-----|
| **A — Connector** | Not offered at present: a new connection to another accounting system cannot be set up | — |
| **B — CSV/Manual** | User has any accounting system (Merit Aktiva, QuickBooks Online, SmartAccounts, Xero, SAP, custom, spreadsheets) | Guided imports from its exports |
| **C — Greenfield** | No prior system (new company, first-time accounting) | Minimal setup, build as you go |
| **D — Hybrid** | Data spread over several systems or files | Several Path B sources |

### Calculate the Gap Period

```
gap_start = cutoff_date + 1 day
gap_end = today
gap_months = months between gap_start and gap_end
```

If `gap_months > 0`, Phase 4 is required. Tell the user: "Your cutoff date is [DATE] but today is [TODAY], so we have a [N]-month gap period. After importing your opening balances, we'll need to bring in transactions for [MONTH] through [MONTH]. I'll help you choose the best approach for that."

### Save Migration State

Store the migration plan for cross-session persistence:

```
manage_agents(
    action="store_memory",
    agent_type="implementation_consultant",
    memory_key="migration_state:ENTITY_ID",
    memory_value='{"path": "B", "cutoff_date": "2025-12-31", "current_phase": 0, "completed_phases": [], "gap_period": {"start": "2026-01-01", "end": "2026-04-06", "months": 4}, "business_type": "consulting"}',
    memory_type="observation",
    confidence=1.0,
    legal_entity_id=ENTITY_ID
)
```

**CP0**: Migration plan documented — path chosen, cutoff date set, gap period calculated, entity confirmed.

Present the plan: "Here's what we'll do: [numbered list of phases that apply]. Let's start with [next phase]."

---

## Mandatory Checkpoints

You MUST verify each checkpoint before proceeding. If a checkpoint fails, STOP and help the user fix it.

- **CP0**: Migration plan documented — path, cutoff date, entity confirmed
- **CP1**: Chart of accounts imported with all 5 types (asset, liability, equity, revenue, expense). Posting profiles configured. Bank accounts created.
- **CP2**: Master data imported — vendor, customer, item, employee counts match expectations
- **CP3a**: Trial balance at cutoff date balances (total debits = total credits)
- **CP3b**: Trial balance matches user's source balance sheet (within rounding tolerance)
- **CP3c**: Subledger records created — AR invoices, AP bills, fixed asset register (if details provided)
- **CP4**: Gap period transactions posted. Trial balance at today balances. *(skip if no gap)*
- **CP5a**: Trial balance at current date balances
- **CP5b**: Balance sheet equation holds (Assets = Liabilities + Equity)
- **CP5c**: Bank balances in system match actual bank balances
- **CP5d**: Fixed asset register reconciles to GL (no material variances)
- **CP5e**: User confirms migration is complete

---

## Phase 1 — Foundation

*Goal: Chart of accounts, posting profiles, and bank accounts in place. Skip if already set up during onboarding.*

### Step 1: Check Existing Setup

```
query("account", filters={"legal_entity_id": ENTITY_ID})
get_onboarding(action="get_checklist", category="accounting")
```

If accounts already exist from onboarding (IFRS or US GAAP template), ask: "You already have [N] accounts set up from the [TEMPLATE] template. Do you want to keep these, or replace them with your own chart of accounts from your old system?"

### Step 2: Set Up Chart of Accounts

**If user wants to upload their own CoA:**
1. Ask them to paste or upload it (CSV, text, or document)
2. Parse and map each account to a type: asset, liability, equity, revenue, expense
3. Show the mapping for review: table of account number, name, type, normal balance
4. Import: `manage_imports(action="accounts", records=[...], legal_entity_id=ENTITY_ID)`
   The account imports need `accounting:write`. An account without `is_global: false` is created for every legal entity, so a caller limited to some entities is refused it (`entity_access_denied`): someone with access to every entity runs the import, or each account is created with `submit(object_type="account", operation="create", ...)`, `is_global: false` and this entity's `legal_entity_id`. The import creates accounts for every entity only: a row with `is_global: false` is reported as imported but no entity sees it.

**If user wants a standard template:**
1. Ask which standard: IFRS or US GAAP
2. Import: `manage_imports(action="standard_coa", template="ifrs"|"us_gaap", legal_entity_id=ENTITY_ID, confirmed=true)`. It needs `accounting:write` and access to every legal entity of the organisation (the chart is for every entity); a caller limited to some entities is refused with `entity_access_denied`.
3. Review with user — ask about their business type and suggest any additional accounts

**If template accounts already exist and user wants to keep them:** Skip to Step 3.

### Step 3: Ensure Posting Profiles and Infrastructure

Check if onboarding waves completed the infrastructure:
```
manage_onboarding(action="get_summary")
```

If pending tasks remain, run waves: `manage_onboarding(action="run_wave")` — repeat until accounting/infrastructure tasks complete. If `run_wave` answers `choices_not_confirmed`, the person has not yet confirmed the onboarding choices: show them the read-back `start` returned (`get_onboarding(action="check_status")` repeats it as `choices_waiting_confirmation`), wait for their reply, and record it with `manage_onboarding(action="confirm_choices", confirmation_token=..., person_reply="<their words>")` before the next wave. If it answers `choices_confirmation_missing`, the setup has no confirmation record at all (saved before that step existed, or not by `start`): ask the person for their choices (`saved_choices` shows what is stored), call `start` again with their answers, show `read_back`, and record their yes with `confirm_choices`. Never confirm on their behalf: the waves build the ledger from those choices, and the record is how a reviewer sees what the person agreed to.

### Step 4: Create Bank Accounts

1. Ask which banks the company uses and get details (bank name, IBAN/account number, currency)
2. From the CoA, identify bank/cash accounts to link
3. Create each: `submit(object_type="bank_account", operation="create", data=json.dumps({"legal_entity_id": ENTITY_ID, "bank_account_code": "CASH-EUR-001", "account_name": "Main operating account", "gl_account_number": "<the bank GL account's number>", "currency": "EUR", "bank_name": "...", "iban": "..."}))`. `bank_account_code`, `account_name`, `gl_account_number` and `currency` are required; read the tool's schema (`get_submissions(action="schema", object_type="bank_account", operation="create")`) rather than guessing fields.

**CP1 checkpoint**: Verify accounts exist for all 5 types. Posting profiles configured. Bank accounts created.

---

## Phase 2 — Master Data

*Goal: Vendors, customers, employees, items, dimensions, and other master data imported.*

### Path B (CSV/Manual)

Guide the user through each data type sequentially. For each type:

1. Explain what it is and why it's needed
2. Show required fields: `get_onboarding(action="get_support", support_type="import_<type>")`
3. Ask user to paste or upload data
4. Validate first: `manage_imports(action="<type>", records=[...], legal_entity_id=ENTITY_ID, validate_only=true)`
5. Fix any validation errors
6. Import: `manage_imports(action="<type>", records=[...], legal_entity_id=ENTITY_ID)`
7. For async imports (>50 records): monitor with `get_imports(action="status", import_id=...)`
8. If the answer says `pending_approval`, nothing is imported yet: the organisation's import review holds it (by default, an import carrying vendor or employee bank details) until an owner or admin approves it. Say who decides and where; do not resend it or drop the bank details to get past the review unless the person asks
9. An identical repeat (same records and options, no new `idempotency_key`) returns the first answer with `idempotent_replay: true` and imports nothing, however much later it is sent. To run the same records again on purpose, pass a new `idempotency_key`

Required fields are the organisation's own: a vendor needs what its `vendor.create` definition requires (as shipped: `vendor_name` and `country`); `get_support` in step 2 reads that definition. When no record of a small import (50 or fewer, not transactions or opening balances) passes and every failure is a field error, the import is refused with nothing written (`refused: true`, `reason_code: "invalid_payload"`, no `import_id`); its message names the fields and rows to fix.

**Import order** (dependencies matter):
1. **Dimension types** (if using dimensions): departments, projects, cost centers
2. **Dimension values**: values for each dimension type
3. **Customers**: customer master records
4. **Vendors**: vendor/supplier master records
5. **Items**: products and services
6. **Employees**: employee records (if using payroll)

### Path C (Greenfield)

For new companies with minimal data:
- Ask what vendors/customers they expect to work with
- Create interactively: `submit(object_type="vendor", operation="create", data='{...}')` or small batch imports
- "You can always add more vendors and customers later as you start transacting"

### Path D (Hybrid)

Import each source's export in the Path B order, and agree with the person which source is authoritative where they overlap.

### After All Imports

Present a summary:
- "Master data import complete:"
- Vendors: X imported
- Customers: Y imported
- Items: Z imported
- Employees: W imported
- Dimensions: N types, M values

**CP2 checkpoint**: Master data counts match user expectations.

---


> **Not the end of this skill.** Continue with "Phase 3 — Opening Balances and Open Transactions" in `SKILL-continued.md` before any write.
