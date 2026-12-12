---
name: estonian-payroll
description: Calculates Estonian payroll (gross-to-net) with income tax, social tax, unemployment insurance, funded pension, and voluntary deductions. Submits results to the ERP via submit_calculation.
---

## Trigger

Activate when the user mentions: calculate payroll, process payroll, run payroll, palgaarvestus, or palga arvestamine for an Estonian legal entity.

## Prerequisites

Before starting, confirm with the user:
1. **Legal entity ID** — which Estonian entity to run payroll for
2. **Payroll run ID** — the draft payroll run to calculate (or offer to create one)
3. **Pay period** — e.g. January 2026

## The rule

You collect facts and ask a person where the records do not answer. A script
calculates. You never work out, round, estimate or state a tax amount, a
deduction or net pay that `scripts/calculate_payroll.py` did not produce: not
in the payload, not in the summary, not in a reply. If the script stops, the
answer comes from a person, never from you.

## Mandatory Checkpoints

You MUST verify each checkpoint before proceeding. If a checkpoint fails, STOP and inform the user.

- **CP1**: Payroll run exists and is in `draft` status
- **CP2**: All employees in the run have active compensation records with a `payment_classification_slug`
- **CP3**: All employees have tax settings
- **CP4**: The `payroll_tax_jurisdiction` rows for EE are loaded and passed to the script unchanged
- **CP5**: `calculate_payroll.py` exits 0 (no open question, no error)
- **CP6**: Submission of the script's payload via `submit_calculation` succeeds

### Step 1: Load Payroll Run & Verify Status

```python
run = get_entity("payroll_run", id=<run_id>)
```

Verify:
- `status` is `draft` (or `calculated` for recalculation)
- `legal_entity_id` matches the target entity
- Note the `payroll_period_id` for date range

**CP1 checkpoint**: Confirm run is in draft status.

### Step 2: Load Employee Data

Fetch all employees included in this payroll run:

> **Note for TSD-bound payrolls:** `employee_compensation.payment_classification_slug` (a real column, e.g. `salary_wage`, `board_fee`) determines the per-payment `c1020_ValiKood` value at TSD generation time. Per-employee TSD attributes (`residency`, `is_pensioner`, `pension_fund_id`, `basic_exemption_code`) live under `master_employees.metadata.tax_filing.{...}`. The calculation step takes `residency` as a fact; whether unemployment insurance applies is a separate fact (`is_pensioner` alone does not settle it: it depends on the kind of pension and the person's age), so ask where the records do not state it. The TSD generator (`/generate-tsd` command) reads them directly when building the XML. `/generate-tsd` assumes none of them: a missing value stops it with a list of employees and fields to answer. Always set `payment_classification_slug` on each `employee_compensation` row at create time, and the `tax_filing` fields when the employee is set up, so the TSD step does not stop. See `references/tsd-codes.md` for the slug → c1020 map.

> **TSD format from the 10/2026 taxation period:** salaries and board fees are filed as the data-based (APA) XBRL GL payments file, one record per payment (`scripts/generate_tsd_apa.py`, `references/apa-tsd-format.md`). The taxation period is the month the money is **paid**, not the salary month: October salary paid on 2 November belongs to the November TSD, due 10 December. Record the actual payment date on the run. The legacy `<tsd_vorm>` XML is only for earlier periods and annexes 3–8 / INF1.

```python
# Get employees for this entity
employees = query("employee", filters={
    "legal_entity_id": <entity_id>,
    "status": "active"
})
```

For each employee, fetch:

```python
# Compensation (salary amount)
comp = query("employee_compensation", filters={
    "employee_id": <emp_id>,
    "effective_to": null
})

# Tax settings (pension tier, basic exemption)
tax = query("employee_tax_settings", filters={
    "employee_id": <emp_id>,
    "effective_to": null
})

# Voluntary deductions (III pillar, court orders, etc.)
deductions = query("employee_deduction", filters={
    "employee_id": <emp_id>,
    "is_active": true
})
```

**CP2 checkpoint**: Every employee has a compensation record.
**CP3 checkpoint**: Every employee has tax settings.

### Step 3: Load Tax Rates

```python
jurisdictions = query("payroll_tax_jurisdiction", filters={
    "country_code": "EE",
    "is_active": true
})
```

Copy the rows into the facts file as they are (`payroll_tax_jurisdictions`).
There is no fallback: a rate the rows do not hold stops the script
(`STOP-RATE-MISSING`). Income and social tax rates per payment type come from
EMTA's payment-type matrix bundled with the plugin; a row that states a
different standard rate stops it too (`STOP-RATE-CONFLICT`).

**CP4 checkpoint**: Tax rates loaded.

### Step 4: Write the Facts and Run the Script

Write one facts file per run, shaped as `scripts/input_schema_payroll.json`.
Map records to facts; do not judge them:

| Fact | From | When it is missing |
|------|------|--------------------|
| `residency` | `master_employees.metadata.tax_filing.residency` | stop: ask |
| `pension_rate` | `employee_tax_settings.pension_tier` (`"2%"`, `"4%"`, `"6%"`), or `0` when the person is not in the funded pension | stop: ask |
| `unemployment_applies` | what the records say about the person (pension age and other cases end it) | stop: ask |
| `tax_free_income` | the exemption the person applied for (`basic_exemption_applied`, `tax_filing.basic_exemption_code`): `[]` for none, `{code, amount}`, or `{"code": "610", "full_monthly": true}` for the whole monthly basic exemption | stop: ask |
| `basic_exemption_used_this_month` | with `full_monthly` only: how much of the 610 exemption this employer's earlier payments this month (another run or file) used, or `0` | stop: ask |
| `payments[].payment_type_code` | `payment_classification.external_code` of the compensation's `payment_classification_slug` | stop: ask |
| `payments[].gross` | `employee_compensation` amount; for a mid-month start or leave, ask the person for the gross (the script does not pro-rate) | error |
| `deductions` | active `employee_deduction` rows, unchanged. `is_pre_tax` defaults to true when a row is created, so most rows stop the script (`STOP-DEDUCTION`) until a person confirms the deduction is taken from net pay (`is_pre_tax: false`) or is tax-free income with its own code | — |

Then run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/calculate_payroll.py" \
  --input /tmp/payroll_facts_<run_id>.json \
  --output /tmp/payroll_result_<run_id>.json \
  --payload-output /tmp/payroll_payload_<run_id>.json
```

- **Exit 0**: calculated. The result file holds `submit_calculation` (the
  payload), `summary` (the table), `trace` (each figure's formula with the
  actual numbers and the rate's source).
- **Exit 3**: stopped. `questions` lists each open point with the employee and
  the question. Put the questions to the person as written, add the answers to
  the facts, run again. Save an answer on the employee record only if the
  person asks you to.
- **Exit 1**: error (for example tax-free income above the monthly maximum or
  above the income left, residency that does not fit the payment type, net pay
  below zero). Show it; do not change figures to make it pass.

What the script calculates, and the stops, are described in
**references/estonian-tax-formulas.md**.

**CP5 checkpoint**: The script exited 0.

### Step 5: Submit Calculation

> **Tip**: run `get_submissions(action='schema', object_type='payroll_run', operation='submit_calculation')` first to confirm the live contract.

Submit the payload file's content unchanged:

```python
submit(
    object_type="payroll_run",
    operation="submit_calculation",
    data=<the content of /tmp/payroll_payload_<run_id>.json>
)
```

The server checks that each employee's `net_pay = gross_pay - total_employee_taxes - total_deductions`
and that the tax lines add up to the totals. It does not check the tax amounts
against the rates: that is why they come from the script. If the server refuses
the payload, show the error; do not edit amounts by hand.

**CP6 checkpoint**: Submission succeeds without validation errors.

### Step 6: Summarize Results

Present the script's `summary` (one row per employee and the totals) as it is:

| Employee | Gross | Employee Taxes | Deductions | Net Pay | Employer Cost |
|----------|-------|---------------|------------|---------|---------------|
| Name 1   | ...   | ...           | ...        | ...     | ...           |
| Totals   | ...   | ...           | ...        | ...     | ...           |

Inform the user that the payroll run is now in `calculated` status and can be approved via:
```python
submit(object_type="payroll_run", operation="approve", data='{"payroll_run_id": <run_id>}')
```

## Error Handling

- **Missing compensation or tax settings**: list the employees, ask the user to create the records. Never create them with assumed values.
- **The script stops (exit 3)**: ask the listed questions; never answer them yourself.
- **The script errors (exit 1)**: show the error and the employee; the facts or the records need correcting.
- **Validation failure on submit**: show the exact error. Do not edit the payload; correct the facts and run the script again.
- **Not covered by the script**: refunds, fringe benefits, special social tax, payments to legal persons. Say so and stop; do not calculate them by hand.
