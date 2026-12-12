# Estonian Payroll Tax Calculation

Every payroll tax amount, deduction and net pay is calculated by
`scripts/calculate_payroll.py`. This page explains what the script does so you
can read its output and its trace. It is not a recipe for calculating by hand:
never state a figure the script did not produce. Input format:
`scripts/input_schema_payroll.json`.

The arithmetic itself is `scripts/ee_tax_math.py`. The TSD generator's amount
check (`generate_tsd_apa.py`) uses the same module, with the rates this script
applied, so the books and the declaration cannot drift apart.

## Where rates and limits come from

Nothing below is written into the script. It reads:

| Value | Source |
|-------|--------|
| Which taxes a payment type carries (social tax, income tax, funded pension, unemployment insurance, tax-free income, treaty rate allowed) | EMTA's payment-type matrix, `scripts/schemas/apa-tsd/payment_types.json`, by payment type and A1 certificate |
| Social tax rate and income tax rate of the payment type | the same matrix |
| Unemployment insurance rates (employee, employer) | `payroll_tax_jurisdiction` row `unemployment`: `employee_rate`, `employer_rate` |
| Monthly minimum social tax base | row `social`: `minimum_wage_base` |
| Monthly maximum of the general basic exemption (code 610) | row `income`: `metadata.basic_exemption` |
| The person's funded-pension rate | the person's own choice: `employee_tax_settings.pension_tier`, or 0 |
| Treaty income tax rate, social tax base below the minimum | stated by a person for that payment |

Where a `payroll_tax_jurisdiction` row also states an income or social tax
rate, it describes the standard rate (the one most payment types in the matrix
carry). For a payment type at that standard rate the two must be equal;
otherwise the script stops (`STOP-RATE-CONFLICT`), because the TSD is checked
against the matrix. A type with its own rate (10% income tax, 13% social tax)
is not compared with the row: the matrix alone decides it.
Of several rows of one tax type in force on the payment date, the one with the
latest `effective_from` applies.

## What is calculated, per payment, in this order

Every amount is rounded to the cent, half up, on each payment; a person's
totals are sums of the rounded payment amounts.

1. **Funded pension (II pillar)**, if the type carries it: `gross × the person's rate`.
2. **Unemployment insurance**, if the type carries it and it applies to the person:
   employee `gross × employee_rate`, employer `gross × employer_rate`.
3. **Social tax**, if the type carries it: `base × social tax rate`. The base is
   the gross, unless the person's gross this month (on payments that carry
   social tax) is below the minimum base: then the script stops and a person
   states the base.
4. **Tax-free income used**: the amounts the person applied for. With
   `full_monthly` for code 610: the configured monthly maximum less what earlier
   payments this month already used (`basic_exemption_used_this_month`, a fact
   the script asks for when it is missing), never more than
   `gross − pension − employee unemployment`.
5. **Income tax**, if the type carries it:
   `max(gross − pension − employee unemployment − tax-free income, 0) × rate`,
   where the rate is the matrix rate, or the treaty rate a person stated for a
   type that allows one (between 0 and the type's standard rate).

Then, per employee:

6. **Voluntary deductions** (`employee_deduction`): `fixed` amount, `percentage`
   of gross, or `per_hour` rate × hours, capped at `annual_limit` less the amount
   already deducted this year. A deduction never lowers income tax: the TSD
   computes income tax from gross − funded pension − employee unemployment −
   tax-free income only. A deduction marked `is_pre_tax` stops the script; if it
   really lowers income tax at source, it is tax-free income with its own code.
7. **Totals**: employee taxes = income tax + funded pension + employee
   unemployment; employer taxes = social tax + employer unemployment;
   net pay = gross − employee taxes − deductions (never below zero);
   employer cost = gross + employer taxes.

## Checks that refuse the input (exit 1)

- Tax-free income above `gross − pension − employee unemployment` on a payment (EMTA rule KR_MVT_08).
- Basic exemption (610) above the monthly maximum for one person across the payments (KR_KOOND_02). The script sees only this input plus `basic_exemption_used_this_month` when it is stated (required with `full_monthly`); exemption used in another file for the same month is otherwise not visible to it.
- Tax-free income on a payment type that does not allow it (KR_MVT_01).
- Residency that does not fit the payment type (KR_VM_03/04).
- A funded-pension rate other than 0, 2, 4 or 6 percent; a stated social tax base below the gross.
- Net pay below zero.
- With a `tsd` block: anything `generate_tsd_apa.py` would refuse.

## Stops: questions for a person (exit 3)

| Code | When |
|------|------|
| `STOP-RESIDENCY` | residency not recorded |
| `STOP-PENSION-RATE` | funded-pension rate not recorded, for a type that carries it |
| `STOP-UNEMPLOYMENT` | whether unemployment insurance applies is not recorded, for a type that carries it |
| `STOP-EXEMPTION` | tax-free income not stated (or an item without an amount) |
| `STOP-EXEMPTION-USED` | the person applied for the full monthly basic exemption, but how much earlier payments this month used is not stated |
| `STOP-EXEMPTION-SPLIT` | tax-free income stated for the person, but more than one payment can carry it |
| `STOP-SOCIAL-MINIMUM` | the person's gross is below the monthly minimum base for social tax |
| `STOP-TREATY-RATE` | the payment type allows a tax-treaty rate and none is stated |
| `STOP-UNKNOWN-TYPE` | the payment type is not in the matrix (or not with this A1 certificate) |
| `STOP-RATE-MISSING` | a rate or limit the payment needs is not in the `payroll_tax_jurisdiction` rows |
| `STOP-RATE-CONFLICT` | a configured rate differs from the matrix's standard rate for a type at that rate |
| `STOP-DEDUCTION` | a deduction marked pre-tax, with an employer match, per hour without hours, or with an annual limit but no year-to-date amount |

All open questions are reported at once. The script never fills one in.

## Tax lines in the payload

| line_type | category | side |
|-----------|----------|------|
| `income_tax` | `employee_deduction` | CR (listed even at 0.00 when the type carries income tax) |
| `unemployment_employee` | `employee_deduction` | CR |
| `pension` | `employee_deduction` | CR |
| `social_tax` | `employer_tax` | BOTH |
| `unemployment_employer` | `employer_tax` | BOTH |

Each `line_type` needs a `payroll_vendor_config` row. A tax that does not apply
(or is 0) has no line, except income tax as noted.

## Worked example (what the script returns)

Salary (type 10) of EUR 3,500 paid in December 2026; funded pension 2%;
unemployment insurance applies; basic exemption 700 applied for; rates as seeded
for Estonia (income 22%, social 33%, unemployment 1.6% / 0.8%).

| Figure | Formula in the trace | Amount |
|--------|----------------------|--------|
| Funded pension | 3500 × 2% | 70.00 |
| Unemployment (employee) | 3500 × 1.6% | 56.00 |
| Unemployment (employer) | 3500 × 0.8% | 28.00 |
| Social tax | 3500 × 33% | 1,155.00 |
| Income tax | max(3500 − 70 − 56 − 700, 0) × 22% | 588.28 |
| Employee taxes | 588.28 + 70 + 56 | 714.28 |
| Net pay | 3500 − 714.28 − 0 | 2,785.72 |
| Employer cost | 3500 + 1155 + 28 | 4,683.00 |

This case is `RuleTest.test_salary_with_basic_exemption` in
`scripts/test_calculate_payroll.py`, with hand-worked cases for every rule,
every stop and the rounding.

## Not calculated by the script

Refunds, fringe benefits (TSD annex 4), special social tax, dividends and
payments to legal persons. Say so and stop; do not calculate them by hand.
