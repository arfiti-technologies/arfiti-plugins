# submit_calculation Payload Format

> **MSEO compatibility:** Master employee IDs identify people; payroll/compensation keep legal-entity employment scope even where their numeric IDs equal the master. A person ID is not a dimension value ID.

## Overview

`scripts/calculate_payroll.py` writes this payload (`--payload-output`, or
`submit_calculation` in its result file). Submit it unchanged via the `submit`
MCP tool; do not build or edit it by hand. This page documents the format so you
can read it. The backend checks the arithmetic identities below and stores the
results in the payroll run; it does not check the tax amounts against the rates.

## MCP Tool Call

```python
submit(
    object_type="payroll_run",
    operation="submit_calculation",
    data=<the content of the payload file the script wrote>
)
```

## Payload Structure

```json
{
    "payroll_run_id": 42,
    "employees": [
        {
            "employee_id": 50,
            "gross_pay": "3500.00",
            "regular_pay": "3500.00",
            "total_employee_taxes": "714.28",
            "total_employer_taxes": "1183.00",
            "total_deductions": "0.00",
            "net_pay": "2785.72",
            "tax_lines": [
                {
                    "line_type": "income_tax",
                    "category": "employee_deduction",
                    "amount": "588.28",
                    "side": "CR",
                    "description": "Income tax 22%"
                },
                {
                    "line_type": "unemployment_employee",
                    "category": "employee_deduction",
                    "amount": "56.00",
                    "side": "CR",
                    "description": "Unemployment insurance (employee) 1.6%"
                },
                {
                    "line_type": "pension",
                    "category": "employee_deduction",
                    "amount": "70.00",
                    "side": "CR",
                    "description": "Funded pension II pillar 2%"
                },
                {
                    "line_type": "social_tax",
                    "category": "employer_tax",
                    "amount": "1155.00",
                    "side": "BOTH",
                    "description": "Social tax 33%"
                },
                {
                    "line_type": "unemployment_employer",
                    "category": "employer_tax",
                    "amount": "28.00",
                    "side": "BOTH",
                    "description": "Unemployment insurance (employer) 0.8%"
                }
            ],
            "unemployment_tax_employee": "56.00",
            "pension_contribution": "70.00",
            "employer_social_tax": "1155.00",
            "employer_unemployment": "28.00",
            "metadata": {
                "country": "EE",
                "calculator": "arfiti-ee/scripts/calculate_payroll.py",
                "residency": "resident",
                "pension_rate": "0.02",
                "unemployment_applies": true,
                "income_tax": "588.28",
                "payments": [
                    {
                        "line_id": "Payroll-42-E50",
                        "payment_type_code": "10",
                        "gross": "3500.00",
                        "social_tax_base": "3500.00",
                        "taxable_income": "2674.00",
                        "tax_free_items": [{"code": "610", "amount": "700.00"}]
                    }
                ]
            }
        }
    ]
}
```

## Field Reference

### Top Level

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `payroll_run_id` | int | Yes | ID of the payroll run (must be in `draft` or `calculated` status) |
| `employees` | array | Yes | List of per-employee calculation results (min 1) |

### Employee Object

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `employee_id` | int | Yes | Employee ID (must be active in the entity) |
| `gross_pay` | decimal | Yes | Total gross pay for the period |
| `regular_pay` | decimal | Yes | Regular pay component (usually = gross_pay) |
| `total_employee_taxes` | decimal | Yes | Sum of all employee-withheld taxes |
| `total_employer_taxes` | decimal | Yes | Sum of all employer taxes |
| `total_deductions` | decimal | Yes | Sum of all voluntary deductions (default: 0) |
| `net_pay` | decimal | Yes | Net pay after all taxes and deductions |
| `ytd_gross` | decimal | No | Year-to-date gross (for reporting) |
| `tax_lines` | array | Yes | Individual tax line items (min 1) |
| `deduction_details` | array | No | Voluntary deduction details |
| `metadata` | object | No | Country-specific metadata |

### Tax Line Object

| Field | Type | Required | Values | Description |
|-------|------|----------|--------|-------------|
| `line_type` | string | Yes | `income_tax`, `social_tax`, `unemployment_employee`, `unemployment_employer`, `pension` | Must match `payroll_vendor_config` line_type |
| `category` | string | Yes | `employee_deduction`, `employer_tax` | Determines GL posting pattern |
| `amount` | decimal | Yes | >= 0 | Tax amount |
| `side` | string | Yes | `CR`, `BOTH` | CR = employee-withheld (credit only), BOTH = employer (debit expense + credit payable) |
| `description` | string | Yes | max 200 chars | Human-readable description |

### Deduction Detail Object

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `deduction_type` | string | Yes | From employee_deductions taxonomy (e.g., `pension_iii`, `court_enforcement`) |
| `deduction_name` | string | Yes | Human-readable name |
| `amount` | decimal | Yes | Deduction amount (>= 0) |
| `is_pre_tax` | bool | No | Always `false` from the script: a deduction never lowers Estonian income tax at source (a pre-tax one stops the script) |
| `master_vendor_id` | int | No | Vendor to pay (overrides payroll_vendor_config) |
| `payable_account_number` | string | No | GL account for liability |
| `expense_account_number` | string | No | GL account for employer expense |

## Validation Rules

The backend validates the following before accepting (`mcp-server/src/validators/payroll.py`):

1. **Net pay formula**: `net_pay = gross_pay - total_employee_taxes - total_deductions`, to the cent
2. **Employee tax sum**: `sum(tax_lines where category=employee_deduction) = total_employee_taxes`, to the cent
3. **Employer tax sum**: `sum(tax_lines where category=employer_tax) = total_employer_taxes`, to the cent
4. **Deduction sum**: `sum(deduction_details) = total_deductions`; `deduction_details` required when it is positive
5. **Sides**: `employee_deduction` lines are `CR`, `employer_tax` lines are `BOTH`
6. **Employee exists**: Each `employee_id` must be an active employee in the entity
7. **Run status**: Payroll run must be `draft` or `calculated`

It does not check any tax amount against a rate: a payload whose figures add up
is accepted whatever the rates. That is why the figures come from the script.

## Example with Voluntary Deductions

Salary of EUR 4,000, funded pension 4%, basic exemption 700, a court order of
EUR 500 and a III pillar contribution of EUR 200 the employee pays from net pay
(both `is_pre_tax: false`). The script's trace:

- Funded pension: 4000 × 4% = 160.00
- Unemployment (employee): 4000 × 1.6% = 64.00
- Income tax: max(4000 − 160 − 64 − 700, 0) × 22% = 676.72 (deductions do not lower it)
- Deductions: 500.00 + 200.00 = 700.00
- Net pay: 4000 − 900.72 − 700 = 2,399.28
- Social tax: 4000 × 33% = 1,320.00; unemployment (employer): 4000 × 0.8% = 32.00

```json
{
    "employee_id": 51,
    "gross_pay": "4000.00",
    "regular_pay": "4000.00",
    "total_employee_taxes": "900.72",
    "total_employer_taxes": "1352.00",
    "total_deductions": "700.00",
    "net_pay": "2399.28",
    "tax_lines": [
        {"line_type": "income_tax", "category": "employee_deduction", "amount": "676.72", "side": "CR", "description": "Income tax 22%"},
        {"line_type": "unemployment_employee", "category": "employee_deduction", "amount": "64.00", "side": "CR", "description": "Unemployment insurance (employee) 1.6%"},
        {"line_type": "pension", "category": "employee_deduction", "amount": "160.00", "side": "CR", "description": "Funded pension II pillar 4%"},
        {"line_type": "social_tax", "category": "employer_tax", "amount": "1320.00", "side": "BOTH", "description": "Social tax 33%"},
        {"line_type": "unemployment_employer", "category": "employer_tax", "amount": "32.00", "side": "BOTH", "description": "Unemployment insurance (employer) 0.8%"}
    ],
    "deduction_details": [
        {"deduction_type": "court_enforcement", "deduction_name": "Court order (synthetic)", "amount": "500.00", "is_pre_tax": false, "payable_account_number": "2710"},
        {"deduction_type": "pension_iii", "deduction_name": "III pillar pension (paid by the employee from net pay)", "amount": "200.00", "is_pre_tax": false, "master_vendor_id": 47, "payable_account_number": "2250"}
    ],
    "unemployment_tax_employee": "64.00",
    "pension_contribution": "160.00",
    "employer_social_tax": "1320.00",
    "employer_unemployment": "32.00",
    "metadata": {"country": "EE", "calculator": "arfiti-ee/scripts/calculate_payroll.py", "residency": "resident",
                 "pension_rate": "0.04", "unemployment_applies": true, "income_tax": "676.72", "payments": ["..."]}
}
```

## After Submission

Once `submit_calculation` succeeds:
1. Run status changes to `calculated`
2. `payroll_run_details` populated with per-employee data
3. `payroll_run_detail_lines` populated with vendor-linked GL lines

Next steps:
- **Approve**: `submit(object_type="payroll_run", operation="approve", data='{"payroll_run_id": <id>}')`
- **Process payment**: `submit(object_type="payroll_run", operation="process_payment", data='{"payroll_run_id": <id>, "payment_date": "YYYY-MM-DD", "bank_account_id": <id>}')`
