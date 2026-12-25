---
name: generate-tsd
description: Generate the Estonian TSD payroll-tax filing for e-MTA from a calculated/approved payroll run — the data-based (APA) XBRL GL payments file from the 10/2026 taxation period, the legacy tsd_vorm XML for earlier periods and annexes 3–8 / INF1.
---

# /arfiti-ee:generate-tsd

Generate the Estonian monthly TSD declaration data for e-MTA.

**Two formats — pick by taxation period:**

| Taxation period | Annex 1/2 payments (salaries, board fees) | Generator |
|---|---|---|
| **10/2026 and later** | **Data-based (APA) XBRL GL**, one record per payment, imported into e-MTA *Väljamaksed* | `scripts/generate_tsd_apa.py` |
| Before 10/2026 | Legacy `<tsd_vorm>` annex XML | `scripts/generate_tsd.py` |
| Annexes 3–8, INF1 (any period, until EMTA moves them in 2027–2028) | Legacy `<tsd_vorm>` XML | `scripts/generate_tsd.py` |

e-MTA rejects the legacy annex XML and annex CSV for APA periods
(KR_VALIDATE_XBRL_FILE_3 / KR_KONVERT_CSV_01). **The taxation period is the
calendar month of the payment date**, not the salary period: October salary paid
on 2 November is November's TSD. Format details:
`skills/estonian-payroll/references/apa-tsd-format.md`.

**How it works:** the command fetches payroll data + universal tax-filing metadata from the ERP, builds a compact JSON payload, and runs the generator for the period. `generate_tsd_apa.py` writes the XBRL GL payments file after pre-checking it against the EMTA business rules a file can break on its own, and `validate_tsd_apa.py` checks that file against EMTA's bundled XSDs; `generate_tsd.py` writes the legacy format (root `<tsd_vorm>`, no namespace, `c{NNN}_*` element naming, mandatory `<vorm>TSD</vorm>`, BOM-prefixed UTF-8) after checking the arithmetic only: no legacy XSD is bundled, so e-MTA's upload is the first schema check.

**Nothing is assumed and nothing is booked unasked.** Missing employee tax data stops the command with a list of what is missing (Step 4). The settlement bill is posted only after the person says yes to it (Step 7b).

This command is the **reference implementation** of the universal country-plugin contract documented in `docs/GUIDES/GUIDE_TAX_FILING_PLUGINS.md` in the Arfiti monorepo. All country-specific data is read via universal MCP tools — no hard-coded country logic in the calling skill.

## Usage

```
/arfiti-ee:generate-tsd <payroll_run_id>
```

Optional: `--month YYYY-MM` if the payroll run spans multiple TSD periods (rare).

## Prerequisites

1. Payroll run is in `calculated` or `approved` status.
2. The org has been onboarded for Estonia — `tax_filing_forms` and `payment_classifications` are seeded for `country_code = "EE"`.
3. Each `master_employees` row in the run has `metadata.tax_filing.*` populated (residency, basic_exemption_code, pension_fund_id, is_pensioner). Nothing is defaulted: a missing value stops the command at Step 4.
4. Each `employee_compensation` row has `payment_classification_slug` set (e.g. `salary_wage`, `board_fee`). A missing slug also stops at Step 4.
5. Python 3.9+ available locally for running `generate_tsd.py`.

## Step 1 — Confirm form is registered for Estonia

```python
forms = query("tax_filing_form", filters={"country_code": "EE", "form_code": "TSD"})
```

Expect 1 row. If 0, the org hasn't run the EE onboarding seeders yet — escalate (run `setup_tax_filing_forms` for this org).

## Step 2 — Fetch payroll data

```python
# Run header → legal_entity_id, period_id
run = get_entity("payroll_run", id=<run_id>)

# Period → year, month for c108/c109
period = get_entity("payroll_period", id=run["payroll_period_id"])
```

`payroll_run_details` (per-employee breakdown) and `payroll_run_detail_lines`
(tax line breakdown: income_tax, social_tax, unemployment_employee,
unemployment_employer, pension) exist in the schema but have no registered
`query()` entity type -- they cannot be fetched through the MCP query tool
today. Do not reconstruct the amounts by hand. Run `scripts/calculate_payroll.py`
on the same facts the run was calculated from (the facts file `/calculate-payroll`
wrote, or rebuilt from `employee_compensation`, `employee_tax_settings`,
`metadata.tax_filing`, `employee_deduction` and the current
`payroll_tax_jurisdiction` rows, see `skills/estonian-payroll/SKILL.md` Step 4),
with a `tsd` block and the actual payment and calculation dates:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/calculate_payroll.py" \
  --input /tmp/payroll_facts_<run_id>.json \
  --output /tmp/payroll_result_<run_id>.json \
  --tsd-output /tmp/tsd_apa_{regcode}_{YYYY-MM}.json
```

The `--tsd-output` file is the APA generator's input (Step 5A), every amount
from the script. A stop (exit 3) is answered by a person, as in
`/calculate-payroll`. Then compare the script's `summary.totals` with the
`payroll_run`'s aggregate fields (`total_gross_pay`, `total_employee_taxes`,
`total_employer_taxes`, `total_deductions`, `total_net_pay`); if they differ,
the run was calculated from other facts: stop and show both, do not file.

```python
details = query("employee_compensation", filters={"legal_entity_id": run["legal_entity_id"], "is_active": True})
```

## Step 3 — Fetch universal tax-filing metadata (no per-country branching)

```python
# Slug → c1020/c1150/c2020/c3010 external code map
classifications = query("payment_classification", filters={"country_code": "EE"})
slug_to_code = {c["slug"]: c["external_code"] for c in classifications["results"]}

# Legal entity (regKood)
entity = get_entity("legal_entity", id=run["legal_entity_id"])
regcode = entity["registry_code"] or entity["tax_id"]
```

## Step 4 — Fetch per-employee filing attributes

For each `employee_id` in `details`:

```python
emp = get_entity("employee", id=<employee_id>)
tax_filing = (emp.get("metadata") or {}).get("tax_filing") or {}
comps = query("employee_compensation", filters={"employee_id": <employee_id>, "is_active": True})
classification_slug = comps["results"][0].get("payment_classification_slug")

missing = [field for field in ("residency", "is_pensioner", "basic_exemption_code")
           if tax_filing.get(field) in (None, "")]
if not classification_slug:
    missing.append("employee_compensation.payment_classification_slug")
payment_type_code = slug_to_code.get(classification_slug)  # e.g. "10" for salary, "21" for board fee
```

**No defaults.** Collect every employee with a missing field before generating
anything, then show the list (employee name, employee id, the missing fields)
and ask the person for each value, or stop. Never fill one in: a guessed
residency, pensioner status or basic exemption files the wrong tax under the
company's name. `basic_exemption_code` is the code of the exemption the employee
applied for, or `none` when they did not apply for one; `none` sends an empty
`tax_free_items` list. Save an answered value on the employee
(`submit(object_type="employee", operation="update", data=…)` into `metadata.tax_filing`) only if the
person asks you to; otherwise use it for this declaration only and say so. A
slug that has no `payment_classification` row for EE stops the command too.

Non-residents (`residency: "non_resident"`) are filed, not skipped: in the APA
file for 10/2026 and later (Step 5A), in Annex 2 of the legacy file before that
(Step 4d).

## Step 4b — Fetch Annex 4 (fringe benefits) data — optional

Annex 4 captures employer-provided fringe benefits (company vehicle, accommodation, etc.) — see `references/tsd-codes.md` for the full c4xxx field list. Skip this step if there are no fringe benefits this month.

```python
# Source 1 (when wired up — future release): expense_reports tagged with item_id whose
# global_item_id starts with 'FRG-' (e.g. FRG-CAR, FRG-MEALS).
# Source 2 (interim): manual entries by the bookkeeper.
# Source 3 (when wired up): a dedicated FRINGE_BENEFIT_RUN transaction type.

# For now, build the annex_4 dict by category from whichever source you have.
# The generator validates and emits only the keys you populate.
annex_4 = {
    "company_vehicle": <sum>,            # c4040_Ts
    "representation_amount": <sum>,      # c4140_EsSumma — total taxable amount
    "special_income_tax": <taxable × 22/78>,    # c4170_TmEj — caller computes
    "social_tax_base": <taxable + special_income_tax>,
    "social_tax": <base × 33%>          # c4180_Sm
    # ... see references/tsd-codes.md for all c4xxx keys
}
```

## Step 4c — Fetch Annex 5 (gifts/donations/entertainment) — optional

Annex 5 is **CoA-driven**: scan transaction lines posting to accounts whose `metadata.filing_categories[]` includes `{form: TSD, annex: 5, code: ...}`. EE seed tags accounts:
- `6850` Business Entertainment → `c5100_KyKuluKuu`
- `6860` Gifts and Hospitality (Non-Employee) → `c5000_Ki`
- `6870` Charitable Donations and Sponsorship → `c5010_IKiKuu`

```python
# Find tagged accounts for the EE entity
accounts = query("account", filters={"legal_entity_id": run["legal_entity_id"]})
annex5_buckets = {}  # c-code → [account_numbers]
for a in accounts["results"]:
    cats = (a.get("metadata") or {}).get("filing_categories") or []
    for cat in cats:
        if cat.get("form") == "TSD" and cat.get("annex") == "5":
            annex5_buckets.setdefault(cat["code"], []).append(a["account_number"])

# Aggregate transaction-line debits on those accounts for the period
totals_by_code = {}  # c-code → Decimal
for code, account_numbers in annex5_buckets.items():
    agg = query(
        "transaction_line",
        group_by=["account_number"],
        aggregates={"debit": "sum"},
        filters={
            "legal_entity_id": run["legal_entity_id"],
            "account_number": {"in": account_numbers},
            "transaction_date": {"between": [period["period_start"], period["period_end"]]},
        },
    )
    totals_by_code[code] = sum(D(r["debit_sum"]) for r in agg["results"])

# Map c-codes to the input-key names used by generate_tsd.py
CODE_TO_KEY = {
    "5000": "general_gifts",
    "5010": "listed_charity_month",
    "5100": "entertainment_month",
    # ... see references/tsd-codes.md for full mapping
}
annex_5 = {CODE_TO_KEY[code]: float(amt) for code, amt in totals_by_code.items() if code in CODE_TO_KEY}

# Compute tax fields (caller's responsibility — see tsd-codes.md formulas)
# Common case: special_income_tax_payable = (entertainment_month - threshold) × 22/78
```

## Step 4d — Split residents / non-residents (Annex 1 vs Annex 2)

For each `details` row from Step 2, route the employee based on `master_employees.metadata.tax_filing.residency`:

```python
resident_persons = []      # → Annex 1
non_resident_persons = []  # → Annex 2

for detail in details["results"]:
    emp = get_entity("employee", id=detail["employee_id"])
    tax_filing = (emp.get("metadata") or {}).get("tax_filing") or {}
    residency = tax_filing["residency"]   # checked in Step 4; never defaulted

    person_block = {
        "personal_id": <from employee_tax_settings.tax_id_number>,
        "full_name": <FIRST LAST in uppercase>,
        "payments": [...]    # copied from calculate_payroll.py's tsd_input.payments (Step 2); never typed or recomputed
    }

    if residency == "non_resident":
        # Annex 2 needs country_of_residence + income_tax_rate per payment
        for payment in person_block["payments"]:
            payment["country_of_residence"] = tax_filing.get("country_of_residence")
            # The rate calculate_payroll.py applied (tsd_input.payments[].check_rates.income_tax): the
            # matrix rate, or the treaty rate a person stated when the script asked (STOP-TREATY-RATE).
            # Never a default.
            payment["income_tax_rate"] = <check_rates.income_tax × 100 from that payment>
            payment["payment_type_code"] = "120"  # or 122 for royalty, etc. — use slug→external_code map
        non_resident_persons.append(person_block)
    else:
        resident_persons.append(person_block)
```

The generator emits `<tsd_L1_0>` only when `resident_persons` is non-empty, and `<tsd_L2_0>` only when `non_resident_persons` is non-empty. Both can coexist for orgs with mixed payrolls.

## Step 4e — Fetch Annex 7 (dividends) + INF1 — optional, December only or as-declared

Annex 7 is populated by querying `DIVIDEND_PAYMENT` transactions for the period:

```python
divs = query("transaction", filters={
    "legal_entity_id": run["legal_entity_id"],
    "transaction_type_code": "DIVIDEND_PAYMENT",
    "transaction_date": {"between": [period["period_start"], period["period_end"]]},
})

if divs["results"]:
    total_dividends = sum(D(t["total_amount"]) for t in divs["results"])
    # Income tax computation (EE: 22% standard; 14% reduced for repeated distributions)
    # Caller computes the tax math — generator just emits.
    annex_7 = {
        "dividends_total": float(total_dividends),                    # c7008_DivKokku
        "equity_social_tax_corrected": float(total_dividends * 0.33), # c7050_OmakapSmKorrig (rolls into header c115_Sm)
        "payable_income_tax": float(total_dividends * 22 / 78),       # c7200_TasutavTm (rolls into header c110_Tm)
    }
```

INF1 is built from the same `DIVIDEND_PAYMENT` transactions (typically only filed in December alongside the year-end TSD). Each transaction's party becomes one INF1 recipient:

```python
if period["period_end"].month == 12 and divs["results"]:
    recipients = []
    for tx in divs["results"]:
        # Party can be vendor (corporate shareholder) or employee (individual shareholder)
        if tx.get("vendor_id"):
            party = get_entity("vendor", id=tx["vendor_id"])
            tax_filing = (party.get("metadata") or {}).get("tax_filing") or {}
            recipients.append({
                "estonian_registry_code": party.get("registry_code"),
                "name": party["vendor_name"],
                "distribution_type_code": "DK",                # see references/tsd-codes.md for full list
                "distribution_amount": float(tx["total_amount"]),
                "tax_rate": 22.00,
                "withheld_tax": float(D(tx["total_amount"]) * Decimal("22") / Decimal("78")),
            })
        elif tx.get("employee_id"):
            emp = get_entity("employee", id=tx["employee_id"])
            recipients.append({
                "estonian_registry_code": <employee_tax_settings.tax_id_number>,
                "name": f"{emp['first_name']} {emp['last_name']}".upper(),
                "distribution_type_code": "DK",
                "distribution_amount": float(tx["total_amount"]),
                # ...
            })

    inf1 = {
        "withheld_tax_total": sum(D(r["withheld_tax"]) for r in recipients if "withheld_tax" in r),
        "taxed_proportion": 1.000000000,  # caller computes — proportion of taxed equity vs total
        "recipients": recipients,
    }
```

## Step 5A — Build the APA input (taxation period 10/2026 and later)

The `--tsd-output` file from Step 2 is this input, amounts included; the shape
below documents it. Do not type or change an amount in it: change the facts and
run `calculate_payroll.py` again.

One record per payment. Dates come from the run, not from the salary period:

- `payment_date` — the day the money left the account: the run's `pay_date`, or
  the payment batch transmit date when it differs. Its month is the taxation
  period; every payment in one file must fall in that month.
- `calculation_date` — the payroll calculation date (the payroll period's end
  date); it may not be later than `payment_date` (EMTA KR_YLD_25).
- `line_id` — a stable id, unique per taxpayer, taxation month and section:
  `Payroll-{run_id}-E{employee_id}`. Keep it: corrections reuse it.
- `action` — `R` add; `M` modify (resend the whole payment, same `line_id`);
  `T` cancel (only `line_id` and `action`). For a correction, let Step 6c decide.
- Also carry `recipient_name`, `payroll_run_id` and `employee_id` on each
  payment: the generator ignores them, and Step 6c uses them to say whose
  payment EMTA questioned.

Before building, look for other payroll runs of the same entity whose payment
date falls in the same month (`query("payroll_run", filters={"legal_entity_id": …})`,
compare `pay_date`). The 700 EUR basic exemption (MVT_610) applies once per person
per month across all of them; the generator refuses a file that exceeds it, but
it cannot see payments already filed in an earlier file — check `tax_return` rows
for the month too.

```jsonc
{
  "regcode": "<regcode>",
  "creator": "<name of the accountant generating the file>",
  "source_application": "Arfiti ERP",
  "payments": [
    {
      "line_id": "Payroll-<run_id>-E<employee_id>",
      "action": "R",
      "section": "EE0201001",                 // EE0201002 for benefits/allowances
      "payment_type_code": "<external_code from Step 3: 10 salary, 21 board fee>",
      "payment_date": "<YYYY-MM-DD>",
      "calculation_date": "<YYYY-MM-DD>",
      "recipient_code": "<employee_tax_settings.tax_id_number, digits only>",
      "residency": "<resident | non_resident, from Step 4 — required>",
      "gross": <gross>,
      "social_tax_base": <usually = gross>,
      "social_tax": <social tax>,
      "pension": <funded pension (II pillar) withheld>,
      "unemployment_employee": <if withheld — none for board fees>,
      "unemployment_employer": <if due — none for board fees>,
      "income_tax": <income tax withheld>,
      "tax_free_items": [{"code": "610", "amount": <basic exemption applied>}]   // [] when none — required
    }
  ]
}
```

Full field list: `scripts/input_schema_tsd_apa.json`. Write the JSON to
`/tmp/tsd_apa_{regcode}_{YYYY-MM}.json`. The generator refuses a payment without
`residency` or `tax_free_items` instead of assuming them. It files natural
persons, residents and non-residents: a non-resident carries
`tax_residency_country`, and an MRR code (`recipient_code_type: "MRR_KOOD"`)
when they have no Estonian personal code. Route special social tax
(EE0201003), refunds and legal-person recipients to the user until the
generator supports them.

## Step 5 — Build the legacy TSD JSON input (periods before 10/2026; annexes 3–8, INF1)

For each resident employee with payments in this period, build one entry in `persons[]`:

```jsonc
{
  "regcode": "<regcode>",
  "year": <YYYY>,
  "month": <MM>,
  "load_mode": "P",                         // "L" for first submission of period; "P" to amend in-progress (default)
  "persons": [
    {
      "personal_id": "<from employee_tax_settings.tax_id_number>",
      "full_name": "<FIRST LAST in uppercase>",
      "payments": [
        {
          "payment_type_code": "<payment_type_code from Step 4>",
          "gross": <gross from calculate_payroll.py's tsd_input payment (Step 2)>,
          "social_tax_base": <usually = gross; differs for partial-month / minimum-base scenarios>,
          "social_tax": <social_tax from that tsd_input payment>,
          "combined_kp": <funded pension (II pillar) only — c1110_Kp>,
          "unemployment_employee": <if non-zero>,
          "unemployment_employer": <if non-zero>,
          "income_tax": <income_tax from that tsd_input payment>,
          "tax_free_items": [
            {"code": "<basic_exemption_code>", "amount": <basic_exemption_amount>}
          ]
        }
      ]
    }
  ],
  "non_resident_persons": <from Step 4d — omit the whole key if no non-residents>,
  "annex_4": <from Step 4b — omit the whole key if no fringe benefits>,
  "annex_5": <from Step 4c — omit the whole key if no gifts/donations/entertainment>,
  "annex_7": <from Step 4e — omit the whole key if no dividends declared this period>,
  "inf1":    <from Step 4e — typically only December; omit otherwise>
}
```

Write this JSON to `/tmp/tsd_data_{regcode}_{YYYYMM}.json`.

## Step 6 — Run the generator

APA periods (10/2026 and later):

```bash
python3 plugins/arfiti-ee/scripts/generate_tsd_apa.py \
  --input /tmp/tsd_apa_{regcode}_{YYYY-MM}.json \
  --output {OUTPUT_DIR}
```

Then check the file against EMTA's XSDs bundled in `scripts/schemas/apa-tsd/`
before anyone uploads it (offline, needs `xmllint`; exit code 0 = valid; without
`xmllint` no schema check has run, so say so):

```bash
python3 plugins/arfiti-ee/scripts/validate_tsd_apa.py {OUTPUT_DIR}/APA_TSD_{regcode}_{YYYY-MM}.xml
```

The generator writes `APA_TSD_{regcode}_{YYYY-MM}.xml` (UTF-8, no BOM) and prints the tax
totals per code (TSD_SM, TSD_KP, TSD_TK, TSD_TTK, TSD_KTM) and their sum. Before
writing it refuses, citing EMTA's rule code: payments in two months, repeated
`line_id`s, a calculation date after the payment date, wrong social tax /
unemployment / income tax arithmetic (income tax = (gross − pension −
employee unemployment − exemptions) × 22%), an exemption larger than the taxable
income, or more than 700 EUR basic exemption for one person in the file.

Legacy format:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/generate_tsd.py" \
  --input /tmp/tsd_data_{regcode}_{YYYYMM}.json \
  --output {OUTPUT_DIR}
```

If `${CLAUDE_PLUGIN_ROOT}` is not set in your shell, use the folder this plugin is installed in (ask the user for it); never search their home folder.

The legacy generator:
- Refuses a payment without `tax_free_items` (`[]` for none) and checks per-row identities (social_tax = base × 33%, income_tax = (gross − pension − employee unemployment − exemptions) × 22%) within ±0.02 tolerance.
- Computes header c110-c119 and Annex 1 c1200-c1250 roll-ups automatically.
- Writes `TSD_YYYYMM_{regcode}.xml` with BOM-prefixed UTF-8.
- Does **not** check the file against an XSD: the plugin bundles no legacy TSD schema. e-MTA checks it on upload; tell the user that is the first schema check.

If validation fails, re-check: did `payroll_run.process_payment` post correctly? Are any `gross` values negative? Did the calculation step round in the wrong direction?

## Step 6b — Send directly to EMTA (APA periods, when connected)

After Step 7 has created the `tax_return`, the file can go to EMTA over X-tee
instead of being uploaded by hand:

```python
submit(object_type="tax_return", operation="transmit", data=json.dumps({
    "return_id": <id from Step 7>,
    "xml_content": <the validated APA_TSD_….xml as text>,
}))
# then, after the estimated processing time:
submit(object_type="tax_return", operation="sync_status", data=json.dumps({"return_id": <id>}))
```

- `status: "processing"` → ask again shortly.
- `result` OK/WARNING with no `blocking` payments → the user confirms the TSD in
  e-MTA, then Step 8's `tax_return.file`.
- `blocking` payments → Step 6c.
- A refusal naming 17266831 means the company has not granted Arfiti the e-MTA
  right yet; a refusal saying X-tee is not configured means this server has no
  connection: use the upload route in Step 8. A refusal saying the registry code
  is not verified for this organisation's company means nobody who may represent
  the company alone has authorised tax filing from this organisation yet: the
  owner or an admin adds the *Estonian tax filing (EMTA)* connection in
  Connectors (step *Verify company*, an eID login); an e-invoicing verification
  does not count. Until then use the upload route. Never retry a refused file
  unchanged.

## Step 6c — EMTA's feedback, and the correction file

**Explain the report.** Save EMTA's report (`sync_status`'s stored
`feedback_xml`, or the e-MTA import report) and the Step 5A input, then:

```bash
python3 scripts/tsd_apa_corrections.py report --feedback /tmp/feedback.xml --input /tmp/tsd_apa_{regcode}_{YYYY-MM}.json
```

Show each row to the user: the person (`recipient_name`, payroll run, employee),
the colour, whether EMTA stored the payment, EMTA's codes and texts, and the next
step. Black means not stored; red blocks confirming the declaration; blue is
stored but not counted; yellow is a warning.

**Build the correction.** After the payroll data is fixed, rebuild the Step 5A
input for the whole month (current data, same `line_id`s) and replay every
file already sent for the month with its report, oldest first. They are on the
return: `get_entity("tax_return", <id>)` → `metadata.transmissions[]` (`file_xml`,
`feedback_xml`; or the files from e-MTA's file list):

```bash
python3 scripts/tsd_apa_corrections.py plan --current /tmp/tsd_apa_{regcode}_{YYYY-MM}.json \
    --sent /tmp/sent_1.xml --feedback /tmp/feedback_1.xml \
    [--sent /tmp/sent_2.xml --feedback /tmp/feedback_2.xml ...] --output /tmp/
```

It writes `tsd_apa_corrections_{regcode}.json` with only what must change:
payments EMTA did not store go again as `R`, changed or still-failing stored
ones as `M`, payments no longer in the payroll as `T`; unchanged ones are left
out. Run that file through Step 6 and send it with Step 6b like any other.

It refuses, with the reason, instead of guessing: a file whose report has not
arrived (fetch it first); a payment whose `line_id` EMTA cancelled earlier (EMTA
refuses it again: give it a new `line_id`); a cancellation EMTA no longer allows
(KR_XBRL_VALJAMAKSED_8). A stored payment with a red or blue error whose data did
not change is listed, not resent: sending the same data again gets the same error.

Keep the ledger in step: a correction that changes amounts follows a payroll
correction (reversal or edit of the run) and a supplemental settlement bill
(Step 7b, shown and posted only after a yes like the first one).

## Step 7 — Persist the return

```python
authority = query("tax_authority", filters={"country_code": "EE", "code": "EMTA-PAYROLL"})

submit(object_type="tax_return", operation="create", data=json.dumps({
    "legal_entity_id": run["legal_entity_id"],
    "return_type": "TSD",
    "tax_authority_id": authority["results"][0]["id"],
    "reporting_period_id": <if period exists in tax_reporting_periods>,
    "return_data": {
        # Save the generated XML's path AND the JSON input for audit trail
        "filing_xml_path": "<output path>",
        "filing_json_input": <the JSON we built in Step 5>,
        "header_totals": {
            "c110_Tm": <income_tax_total>,
            "c115_Sm": <social_tax_total>,
            "c116_Tk": <unemployment_total>,
            "c117_Kp": <pension_total>,
            "c118_KohustKokku": <total_obligation>
        },
        "person_count": <len(persons)>,
        "payment_row_count": <total payments across persons>
    }
}))
```

For an APA file, store `filing_xml_path`, the Step 5A JSON as `filing_json_input`,
`taxation_period` ("YYYY-MM") and the generator's totals per tax code
(`TSD_KTM` → income tax, `TSD_SM` → social tax, `TSD_TK` + `TSD_TTK` →
unemployment, `TSD_KP` → pension, `TOTAL` → total obligation) in `return_data`;
Step 7b uses the same totals.

## Step 7b — Propose the settlement bill, post it only after a yes

The declaration is the moment the collectible total is known, so this step
prepares one AP bill per authority vendor. **It is a ledger posting: show it
and post it only after the person says yes.** Once posted, everything is the
ordinary AP chain: payment proposals pick the bill up, the batch transmits, the
bank-statement confirmation applies the payment, `bills_collector` chases a
real due date. Do **not** pay the authority outside this bill — entities using
this flow have the authority vendor listed in `payroll.tax_bill_vendor_ids`,
which removes it from payroll payment batches and makes the bank processor
refuse unapplied payments to it.

```python
# 1. Per-entity mapping: line_type → (vendor, payable account). NEVER hardcode
#    accounts or vendor ids — this is entity configuration.
cfg = query("payroll_vendor_config",
            filters={"legal_entity_id": run["legal_entity_id"], "is_active": True})
by_line_type = {r["line_type"]: r for r in cfg["results"]}

# 2. Map the declared header totals onto payable accounts.
#    Every euro of c118_KohustKokku must land on exactly one bill line:
components = [
    ("income_tax",            income_tax_total),      # c110_Tm
    ("social_tax",            social_tax_total),      # c115_Sm
    ("unemployment_employee", unemployment_total),    # c116_Tk (employee+employer share the payable account)
    ("pension",               pension_total),         # c117_Kp
]
lines_by_vendor = {}   # master_vendor_id → {account_number → amount}
for line_type, amount in components:
    if amount == 0:
        continue
    r = by_line_type[line_type]   # KeyError = config gap → STOP, fix payroll_vendor_config
    lines_by_vendor.setdefault(r["master_vendor_id"], {})
    acct = lines_by_vendor[r["master_vendor_id"]]
    acct[r["payable_account_number"]] = acct.get(r["payable_account_number"], 0) + amount

# 3. Anything else inside c118 (Annex 7 dividend CIT, Annex 4/5 special income
#    tax) gets its own line on the account its accrual journal credited —
#    e.g. the corporate income tax payable account credited by the 22/78
#    dividend gross-up JE. Then HARD-STOP unless everything reconciles:
assert sum(sum(a.values()) for a in lines_by_vendor.values()) == total_obligation, \
    "bill lines must sum to c118_KohustKokku — find the unmapped component before posting"

# 4. One bill per authority vendor (EE: all line types map to the single EMTA
#    vendor → exactly one bill). Discover org-required fields FIRST — several
#    orgs require header dimensions on postings:
get_submissions(action="schema", object_type="transaction", operation="post")

# period = the TAXATION month (APA: month of the payment date). October salary
# paid 2 November → period 2026-11, bill dated in November, due 10 December.
period_str = f"{year}-{month:02d}"
due = <10th of the month AFTER the taxation month>   # November TSD → due 10 December
```

**Ask before posting.** For each bill, show the person:

- the vendor (name and id),
- each line: the tax (income tax, social tax, unemployment, funded pension, any
  other component from step 3), the payable account and the amount, and the
  total, which equals the declared total obligation,
- the bill date (the payment date), the due date, and the reference number
  `TSD-{legal_entity_id}-{YYYY-MM}`,

then ask whether to post it, and end your turn. Post only on their yes.

On **no** (or no answer): post nothing. The declaration stays prepared (the
file and the `tax_return` from Step 7 are kept). Say plainly that the payable
is **not booked**: the taxes stay on the payroll liability accounts, no bill
is in the AP queue, and the payment proposal will not pay EMTA. Step 7b can be
run again later for the same return; the reference keeps it to one bill.

On **yes**:

```python
settlement_bill_ids = []
for vendor_id, accounts in lines_by_vendor.items():
    result = submit(object_type="transaction", operation="post", data=json.dumps({
        "transaction_type_code": "AP_INVOICE",
        "legal_entity_id": run["legal_entity_id"],
        "vendor_id": vendor_id,
        "invoice_date": "<the payment date — inside the taxation month>",
        "due_date": due,
        "reference_number": f"TSD-{run['legal_entity_id']}-{period_str}",
        "description": f"TSD settlement {period_str}",
        "lines": [
            {"account_number": acct, "amount": amt,
             "description": f"TSD {period_str} — {acct}"}
            for acct, amt in accounts.items()
        ],
        # plus dimensions/fields the schema call above marked required
        "metadata": {"source": "payroll_tax_settlement",
                     "tax_return_id": <id from Step 7>,
                     "tsd_period": period_str},
    }))
    settlement_bill_ids.append(result["transaction_id"])

# Idempotency: the AP_INVOICE executor rejects a duplicate (vendor +
# reference_number) that is already posted. On a re-run, treat that rejection
# as "already done" — look the bill up by reference and reuse its id. Never
# post a second bill for the same period.

# 5. Link return ↔ bill both ways:
submit(object_type="tax_return", operation="update", data=json.dumps({
    "return_id": <id from Step 7>,
    "return_data": {**return_data, "settlement_bill_ids": settlement_bill_ids},
}))
```

A correction TSD for an already-billed period posts a **supplemental** bill for
the positive delta with reference `TSD-{le}-{period}-K1` (a negative delta is a
vendor credit) — the base reference stays unique, so idempotency holds.

## Step 8 — Filing instructions to user

After successful generation, show:

1. Path of the generated XML file: `APA_TSD_{regcode}_{YYYY-MM}.xml` (APA) or `TSD_YYYYMM_{regcode}.xml` (legacy)
2. Totals summary (income tax, social tax, unemployment, pension, total obligation)
3. Filing steps, **APA periods**:
   - Log in to **e-MTA** at https://maasikas.emta.ee with ID-card or Smart-ID
   - **TSD → Väljamaksed (payments) → Veel tegevusi → Impordi XML/ZIP-failist (XBRL)**, choose the taxation month and the file
   - Check the import under **Failide nimekiri → Raport**: OK, or EMTA's errors per payment (black: not saved; blue: saved but not counted; red: blocks confirmation; yellow: warning). Download the report and build the correction with Step 6c
   - Confirm the TSD in e-MTA once the payments are correct
4. Filing steps, **legacy format**:
   - Log in to **e-MTA** at https://maasikas.emta.ee with ID-card or Smart-ID
   - Navigate to **Declarations → TSD → Create** for the period (or **Amend** if `load_mode = P` and a draft already exists)
   - Choose **Upload XML** and select the generated file
   - Review the parsed declaration on screen
   - Sign digitally and submit
5. Deadline: **10th of the month after the taxation month** (same day as tax payment)
6. After confirmation, ask user for the e-MTA confirmation number, then call:
   ```python
   submit(object_type="tax_return", operation="file", data=json.dumps({
       "return_id": <id from Step 7>,
       "confirmation_number": "<from portal>",
       "filing_date": "<YYYY-MM-DD>"
   }))
   ```

7. Payment: if the person said yes in Step 7b, the settlement bill is in the AP
   queue and the payment proposal pays it by the same 10th-of-month deadline; do
   not instruct the user to pay the authority manually outside that bill. If they
   said no, say again that the payable is not booked and nothing will pay EMTA
   until the bill is posted (Step 7b) or they pay it another way they choose.

## Output

- `APA_TSD_{regcode}_{YYYY-MM}.xml` — the XBRL GL payments file (APA periods), or `TSD_YYYYMM_{regcode}.xml` — the legacy XML
- `tax_return` row in the ERP linking the XML, JSON input, and header totals
- Only after the person's yes in Step 7b: AP bill(s) `TSD-{legal_entity_id}-{YYYY-MM}` to the authority vendor(s) — the payable the payment chain settles; ids stored in `return_data.settlement_bill_ids`

## Validation

**APA file:** `generate_tsd_apa.py` pre-checks the file against the EMTA business
rules a file can break on its own (`APA_TSD_arireegid_20260724.xlsx`), and
`validate_tsd_apa.py` checks it against EMTA's XSDs offline (the schemas are in
`scripts/schemas/apa-tsd/`: EMTA's APA restrictions on top of the XBRL GL 2015
taxonomy). e-MTA runs the full rule set on import and reports in *Failide nimekiri
→ Raport*. `scripts/test_generate_tsd_apa.py` pins the generator to the
structure of the file e-MTA accepted on 02.11.2026 (invented codes and amounts) and to EMTA's cancellation
example, and schema-validates every variant it writes:

```bash
cd plugins/arfiti-ee && python3 -m unittest scripts/test_generate_tsd_apa.py
```

**Legacy file:** the generator checks the arithmetic only; it does not validate
against EMTA's XSD, and the plugin does not bundle that schema. If the user has
EMTA's TSD XSD, they can check the file themselves before uploading:

```bash
xmllint --noout --schema /path/to/emta_tsd_schema.xsd /path/to/TSD_YYYYMM_REGCODE.xml
# Output: ".../TSD_YYYYMM_REGCODE.xml validates"
```

Otherwise e-MTA's upload is the schema check.

If the settlement bill was posted, verify it: `get_entity("transaction", <settlement_bill_id>)` —
posted, vendor = the authority, its `related.lines` with `line_role: "document"` sum
to `c118_KohustKokku` (the bill's generated `control` line repeats the total and is
not added), due the 10th of the
following month, and `tax_return.return_data.settlement_bill_ids` points back at it.

## See also

- `references/apa-tsd-format.md` — data-based (APA) XBRL GL payments format
- `references/tsd-format.md` — legacy XSD structure and emit rules
- `references/tsd-codes.md` — `c1020_ValiKood`, `c1150_TuliKood`, `c3010_TuliKood` lookup tables
- `scripts/generate_tsd_apa.py` — the APA generator; `scripts/generate_tsd.py` — the legacy generator
- `docs/GUIDES/GUIDE_TAX_FILING_PLUGINS.md` in the Arfiti monorepo — the universal country-plugin contract
