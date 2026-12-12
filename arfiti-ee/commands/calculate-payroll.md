---
name: calculate-payroll
description: Calculate gross-to-net payroll for an Estonian legal entity and submit results to the ERP.
---

# /arfiti-ee:calculate-payroll

Calculate Estonian payroll for a draft payroll run.

## Usage

```
/arfiti-ee:calculate-payroll <payroll_run_id>
```

## What This Command Does

You collect facts; a script calculates. You never work out or state a tax
amount, net pay or deduction yourself: every figure comes from
`scripts/calculate_payroll.py`.

1. Loads the payroll run and verifies it's in `draft` status (or `calculated` for a recalculation)
2. Fetches the active employees with compensation, tax settings, deductions and `metadata.tax_filing`
3. Fetches the organisation's `payroll_tax_jurisdiction` rows for EE, unchanged
4. Writes the facts file (`scripts/input_schema_payroll.json`) and runs the script:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/calculate_payroll.py" \
     --input /tmp/payroll_facts_<run_id>.json \
     --output /tmp/payroll_result_<run_id>.json \
     --payload-output /tmp/payroll_payload_<run_id>.json
   ```
   If `${CLAUDE_PLUGIN_ROOT}` is not set in your shell, use the folder this plugin is installed in (ask the user for it); never search their home folder.
5. **Exit code 3 = stop.** The script lists every question a person must answer
   (residency, funded-pension rate, unemployment insurance, tax-free income or
   its split, a social tax base below the minimum, a treaty rate, an unknown
   payment type, a missing or conflicting rate, a deduction it cannot
   calculate). Ask them exactly as written, add the answers to the facts file,
   and run the script again. Never fill an answer in yourself.
   **Exit code 1 = error.** Show it; do not adjust the facts to make it pass.
6. Submits the payload file's content unchanged via `submit_calculation`
7. Presents the script's summary table (`summary` in the result file)

## Prerequisites

- Payroll run must exist in `draft` status
- All employees must have:
  - Active `employee_compensation` record with `payment_classification_slug`
  - Active `employee_tax_settings` record
  - `master_employees.metadata.tax_filing.residency`, and the tax-free income they applied for
- `payroll_tax_jurisdiction` rows for EE: `unemployment` (employee and employer rates),
  `social` (`minimum_wage_base`), `income` (`metadata.basic_exemption`)
- Entity must have `payroll_vendor_config` configured for Estonian taxes
- See **skills/estonian-payroll/SKILL.md** for full checkpoint list

## After Calculation

The payroll run transitions to `calculated` status. Next steps:

```
# Review and approve
submit(object_type="payroll_run", operation="approve", data='{"payroll_run_id": <id>}')

# Process payment (creates GL transaction + payment batch)
submit(object_type="payroll_run", operation="process_payment", data='{"payroll_run_id": <id>, "payment_date": "YYYY-MM-DD", "bank_account_id": <id>}')
```

Keep the result file: `/generate-tsd` runs the same script on the same facts
(with the `tsd` block) for the month the money is paid, so the declaration
carries the figures the books carry.

## Example Output

The table is the script's `summary`, shown as it is:

```
Estonian Payroll Calculation - December 2026
Entity: OÜ Example (ID: 12)
Payroll Run: #42

| Employee         | Gross     | EE Taxes  | Deductions | Net Pay   | ER Cost   |
|------------------|-----------|-----------|------------|-----------|-----------|
| Synthetic Person | 3,500.00  | 714.28    | 0.00       | 2,785.72  | 4,683.00  |
| Totals           | 3,500.00  | 714.28    | 0.00       | 2,785.72  | 4,683.00  |

Payroll run #42 is now in 'calculated' status.
Approve with: submit(object_type="payroll_run", operation="approve", ...)
```
