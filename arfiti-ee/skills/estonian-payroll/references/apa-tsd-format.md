# Data-based TSD (APA) payments file — XBRL GL

From the **10/2026 taxation period** e-MTA takes TSD annex 1/2 data as
data-based reporting (*andmepõhine aruandlus*, APA): one XBRL GL record per
payment, imported in e-MTA under **TSD → Väljamaksed → Veel tegevusi →
Impordi XML/ZIP-failist (XBRL)** (or sent over X-tee). e-MTA builds the TSD
from the payments; the accountant confirms it. The legacy `<tsd_vorm>` annex
XML and the annex CSV are rejected for these periods. Annexes 3–8 and INF1 stay
on the legacy form for now (moving in 2027–2028).

Generator: `scripts/generate_tsd_apa.py`. Its input, with every tax amount, is
written by `scripts/calculate_payroll.py` from the payroll facts (a `tsd` block
in the facts → `tsd_input` / `--tsd-output`); never type the amounts by hand.
The calculator reproduces the reference file below byte for byte from facts
alone. Reference file: `scripts/fixtures/apa_tsd_accepted_2026-11_synthetic.xml`.
It has the structure of the file e-MTA accepted for Arfiti Technologies OÜ on
02.11.2026; its personal codes, creator and pay and tax amounts are invented.

Source: EMTA APA TSD technical files, https://ncfailid.emta.ee/s/TiG3ajyNdETfLK4
(developer guide, business rules `APA_TSD_arireegid_20260724.xlsx`, payment-type
matrix, examples, XSDs, X-tee guide, OpenAPI).

## Taxation period

The **month of the payment date**, not the salary period. October salary paid on
2 November is reported in the November TSD and paid by 10 December. A file holds
one taxation month: `periodCoveredStart`/`periodCoveredEnd` are its first and last
day, and every payment's `documentDate` must fall inside it.

## File structure

```
xbrli:xbrl                       namespaces + schemaRef as in EMTA examples
├── xbrli:context id="now"       entity = registry code (scheme ariregister.rik.ee),
│                                instant = creation date
├── xbrli:unit id="eur" / "NotUsed"
└── gl-cor:accountingEntries
    ├── gl-cor:documentInfo       entriesType=other, uniqueID '<regcode>-<datetime>',
    │                             language iso639:et, creationDate, gl-bus:creator,
    │                             entriesComment, periodCoveredStart/End,
    │                             gl-bus:sourceApplication, defaultCurrency iso4217:eur
    ├── gl-cor:entityInformation  organizationIdentifier = registry code,
    │                             organizationDescription = ARIREGISTRIKOOD
    └── gl-cor:entryHeader        one per section; entryNumber =
        │                         EE0201001 payments | EE0201002 benefits |
        │                         EE0201003 special social tax (not supported yet)
        └── gl-cor:entryDetail    one per payment (see below)
```

## One payment (entryDetail)

| Element | Meaning |
|---|---|
| `lineNumber` | Unique record id within taxpayer + taxation month + section; corrections refer to it |
| `lineNumberCounter` | 1, 2, … within the section |
| `account/accountSub` `VALJAMLIIK2023ap` | Payment type (10 salary, 21 board fee, …) |
| `account/accountSub` `TOIMINGUTYYP2023ap` | Action: R add, M modify, T cancel |
| `amount` | Gross payment |
| `account/accountSub` country roles | Optional; see *Non-residents and country roles* below |
| `identifierReference` | Personal code: `identifierCode` = country + code (`EE…`, also for a non-resident with an Estonian code), `identifierDescription` = ISIKUKOOD. MRR code (EMTA's code for a foreigner without one): the code as issued, no prefix, `MRR_KOOD` |
| `documentDate` | Payment date |
| `measurable` TSD01 / SYNDMUS2017ap | `measurableStartDateTime` = calculation date (≤ payment date) |
| `measurable` MVT_610 | Basic exemption applied |
| `measurable` TSD_SMVM | Social-tax base (required when the payment type carries social tax) |
| `taxes` TSD_SM | Social tax 33% |
| `taxes` TSD_KP | Funded pension withheld |
| `taxes` TSD_TK / TSD_TTK | Unemployment premium, employee 1.6% / employer 0.8% (not on board fees) |
| `taxes` TSD_KTM | Income tax withheld = (gross − KP − TK − MVT) × 22% |

A **cancellation** (T) carries only `lineNumber`, `lineNumberCounter` and the
action `accountSub`. A **modification** (M) resends the whole payment with the
same `lineNumber`.

## Non-residents and country roles

A country is an extra `accountSub` after the action: the ISO code, its
classifier, and the role it plays (`segmentParentTuple`, role classifier
`RIIGIROLL2022ap`), as in EMTA's example file:

| Input key | Role | Country classifier | When |
|---|---|---|---|
| `tax_residency_country` | `RR_MAKSURESIDENTSUSE_RIIK` | `RTK2T2013ap` | A non-resident's country of tax residence; must match EMTA's register (KR_ISIK_6) |
| `a1_country` | `RR_A1` | `A1_RIIGID_enum` | Social security certificate (A1/E101): `EE` for work abroad under Estonian insurance, a foreign country for work in Estonia under that country's |
| `work_country` | `RR_TOOKOHA_ASUKOHT` | `RTK2T2013ap` | Required with an A1 country (KR_YLD2_06); abroad needs an Estonian A1 (KR_YLD2_07/08); not `EE` with an Estonian A1 (KR_YLD2_09) |

The payment type decides what may be declared. EMTA's payment-type matrix
(`APA_TSD_valjamakseliikide maatrikstabel`, natural-person rows) is bundled as
`scripts/schemas/apa-tsd/payment_types.json`: per type and A1 variant (none /
Estonian / foreign), whether it is for residents or non-residents, the social
and income tax rates, and whether unemployment premiums, funded pension and
tax-free income are allowed. Examples: `10` salary to a resident; with an
Estonian A1 it carries social tax and premiums but no income tax or exemption;
with a foreign A1 only income tax. `120` salary to a non-resident: no funded
pension; the basic exemption only for an EEA resident with a valid residence
certificate (EMTA checks, KR_MVT_06/07). Types that allow a tax-treaty rate
(e.g. `150` artists, `123` service contracts) are recomputed only when the
input states the rate it used (`check_rates.income_tax`, which
`calculate_payroll.py` writes); EMTA checks the rate against the treaty (KR_TM_3).

Accepted in EMTA's test environment on 2026-11-11: salaries (`120`) to
non-residents with Estonian personal codes and with an MRR code, tax residence
DE / FI / LT, and a resident's salary (`10`) with an Estonian A1 for work in
Finland; every tax as computed by the generator.

## Schema validation

`scripts/validate_tsd_apa.py <file>` validates offline with xmllint against the
schemas in `scripts/schemas/apa-tsd/` (EMTA's APA restrictions of gl-cor, gl-bus
and gl-muc on top of the XBRL GL 2015-03-25 taxonomy; sources in that folder's
README). A file that fails here is refused by e-MTA with KR_VALIDATE_XBRL_FILE_3.

## EMTA error categories (import report)

| Category | Effect |
|---|---|
| Black (MUST) | Not saved (file or record level) |
| Blue (SININE) | Saved, but its taxes are not counted in the TSD |
| Red (PUNANE) | Saved and counted, but the TSD cannot be confirmed until fixed |
| Yellow (KOLLANE) | Warning only |

The generator pre-checks the rules a file can break on its own and cites the
rule code in its message: KR_VALIDATE_XBRL_FILE_7 (one month), KR_XBRL_VALJAMAKSED_1/2/3/7/12/16/17,
KR_YLD_11, KR_YLD_25, KR_SM_04, KR_TK_3, KR_TTK_2, KR_MVT_08, KR_KOOND_02, KR_TM_4.
Rules that need EMTA's registers (pension obligation, residency, earlier filings)
are checked by e-MTA on import.

The amount checks use `scripts/ee_tax_math.py`, the module `calculate_payroll.py`
calculates with, so the declaration is checked exactly as the books were worked
out (to the cent, ±0.02). The payment-type matrix rate is binding wherever the
matrix states one: a `check_rates.social_tax` or `income_tax` that differs from
it is refused. What the matrix does not hold comes from the input:
`check_rates.unemployment_employee` / `unemployment_employer`, a treaty
`check_rates.income_tax` (between 0 and the type's standard rate) and the file's
`basic_exemption_monthly_max` (positive), which `calculate_payroll.py` fills with
the rates it applied from the organisation's configuration. Without them (input
written by hand) the defaults in `ee_tax_math.CHECK_DEFAULTS` apply. Neither key
is written to the file.

## Corrections and the action of each payment

What a correction must say depends on what EMTA **stored**, which depends on
every earlier file's report:

| EMTA said | Stored? | Fix with |
|---|---|---|
| Black | no | the same payment again as new, `R` |
| Red or blue | yes | `M` (whole payment, same `line_id`) |
| Yellow / OK | yes | nothing; `M` only if the payroll changed |
| a payment no longer due | yes | `T` (only `line_id`) |

`R` is refused for any `line_id` EMTA has ever had in that month and section,
cancelled ones included (KR_XBRL_VALJAMAKSED_4): a cancelled payment comes back
only under a new `line_id`. `M` and `T` need a stored, uncancelled payment
(KR_XBRL_VALJAMAKSED_5/6). A taxed payment of a period before last year, or of
last year after 15 February, cannot be cancelled (KR_XBRL_VALJAMAKSED_8).

`scripts/tsd_apa_corrections.py` applies these rules: `report` explains one
feedback report per payment; `plan` replays every file sent for the month with
its report and writes only the needed R/M/T payments. A rule's colour comes from
its code (`scripts/schemas/apa-tsd/rule_categories.json`, from EMTA's business
rules), because older reports print only `ERROR`.

## Not supported yet

Legal-person recipients (registry code), ship crew (`RR_LAEVAPERE_RIIK` and its
payment types), recomputing tax-treaty rates, refunds (TSD02 with negative
amounts), section EE0201003 (special social tax), EMTA's calculator service. Submission over X-tee is the server's
`tax_return.transmit` (see `commands/generate-tsd.md` Step 6b).
