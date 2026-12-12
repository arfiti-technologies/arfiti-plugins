#!/usr/bin/env python3
"""generate_tsd_apa.py — Estonian data-based TSD (APA) payments file in XBRL GL.

From the 10/2026 taxation period e-MTA accepts TSD annex 1/2 data only as
data-based reporting ("andmepõhine aruandlus", APA): one XBRL GL record per
payment. The old <tsd_vorm> annex XML and the annex CSV are rejected
(KR_VALIDATE_XBRL_FILE_3, KR_KONVERT_CSV_01). Use generate_tsd.py only for
periods before 10/2026 and for annexes 3-8 / INF1.

Format reference: EMTA APA TSD technical files (business rules
APA_TSD_arireegid_20260724.xlsx, examples APA_TSD_lahteandmed_*_20251017.xml),
https://ncfailid.emta.ee/s/TiG3ajyNdETfLK4, and the file e-MTA accepted for
17266831 on 02.11.2026. See references/apa-tsd-format.md.

Scope:
  - sections EE0201001 (payments) and EE0201002 (benefits/allowances)
  - actions R (add), M (modify: resend the whole payment, same line id),
    T (cancel by line id)
  - natural persons identified by Estonian personal code or by the MRR code
    EMTA issues to foreigners without one; residents and non-residents
  - country roles: tax residency (RR_MAKSURESIDENTSUSE_RIIK), A1 certificate
    country (RR_A1) and work location (RR_TOOKOHA_ASUKOHT)
  - which taxes, exemptions and A1 variants a payment type allows comes from
    EMTA's payment-type matrix (schemas/apa-tsd/payment_types.json)
  Not yet: EE0201003 special social tax, refunds (TSD02), legal-person
  recipients (registry code), ship crew (RR_LAEVAPERE_RIIK), tax-treaty rates
  (recomputed only when the input states the rate in check_rates), EMTA's
  calculator service.

The taxation period is the calendar month of the PAYMENT date, not the salary
period: October salary paid on 2 November belongs to the November TSD.

Usage:
    python3 generate_tsd_apa.py --input /tmp/tsd_apa.json --output /tmp/
"""

from __future__ import annotations

import argparse
import calendar
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# The arithmetic of the pre-checks is ee_tax_math.py, the module calculate_payroll.py
# calculates with, so the declaration is checked exactly as the books were worked
# out. The payment-type matrix rate is binding wherever the matrix states one;
# rates it does not hold (unemployment insurance, a treaty rate, the basic
# exemption cap) come from the input (payments[].check_rates,
# basic_exemption_monthly_max: calculate_payroll.py writes the ones it applied),
# else ee_tax_math.CHECK_DEFAULTS.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ee_tax_math as tax  # noqa: E402

ROUND_2 = Decimal("0.01")

# --- EMTA classifiers -----------------------------------------------------------
SECTIONS = ("EE0201001", "EE0201002")
DEFAULT_SECTION = "EE0201001"
ACTIONS = ("R", "M", "T")
CODE_TYPES = ("ISIKUKOOD", "MRR_KOOD")
#: The caller states each recipient's residency; the generator never assumes "resident".
RESIDENCIES = ("resident", "non_resident")
# An MRR code is written as EMTA issued it; a personal code carries its country prefix.
UNPREFIXED_CODE_TYPES = ("MRR_KOOD",)
# Country roles (RIIGIROLL2022ap): input key → (role, accountSubType of the country).
COUNTRY_ROLE_SCHEMA = "RIIGIROLL2022ap"
COUNTRY_ROLES = (
    ("tax_residency_country", "RR_MAKSURESIDENTSUSE_RIIK", "RTK2T2013ap"),
    ("a1_country", "RR_A1", "A1_RIIGID_enum"),
    ("work_country", "RR_TOOKOHA_ASUKOHT", "RTK2T2013ap"),
)
HOME_COUNTRY = "EE"
PAYMENT_TYPES_PATH = Path(__file__).resolve().parent / "schemas" / "apa-tsd" / "payment_types.json"
CALCULATION_EVENT = "TSD01"  # measurableID: calculation date of the payment
EVENT_SCHEMA = "SYNDMUS2017ap"
PAYMENT_TYPE_SCHEMA = "VALJAMLIIK2023ap"
ACTION_SCHEMA = "TOIMINGUTYYP2023ap"
ENTRIES_COMMENT = "Andmepõhise aruandluse väljamaksete andmed MTA-le"

# Tax records, in the order e-MTA's own examples emit them:
# (input key, taxCode)
TAX_FIELDS = (
    ("social_tax", "TSD_SM"),
    ("pension", "TSD_KP"),
    ("unemployment_employee", "TSD_TK"),
    ("unemployment_employer", "TSD_TTK"),
    ("income_tax", "TSD_KTM"),
)

NAMESPACES = (
    ("xbrli", "http://www.xbrl.org/2003/instance"),
    ("xlink", "http://www.w3.org/1999/xlink"),
    ("xbrll", "http://www.xbrl.org/2003/linkbase"),
    ("xsi", "http://www.w3.org/2001/XMLSchema-instance"),
    ("gl-usk", "http://www.xbrl.org/int/gl/usk/2015-03-25"),
    ("gl-cor", "http://www.xbrl.org/int/gl/cor/2015-03-25"),
    ("gl-ext", "http://www.xbrl.org/int/gl/ext/2015-03-25"),
    ("iso639", "http://www.xbrl.org/2005/iso639"),
    ("iso4217", "http://www.xbrl.org/2003/iso4217"),
    ("gl-plt", "http://www.xbrl.org/int/gl/plt/2015-03-25"),
    ("gl-bus", "http://www.xbrl.org/int/gl/bus/2015-03-25"),
    ("gl-muc", "http://www.xbrl.org/int/gl/muc/2015-03-25"),
)
SCHEMA_LOCATION = (
    "http://www.xbrl.org/int/gl/plt/2015-03-25 "
    "https://www.xbrl.org/taxonomy/int/gl/2015-03-25/plt/case-c-b-m-u-t/gl-plt-all-2015-03-25.xsd"
)
SCHEMA_REF = "../plt/case-c-b-m-e/gl-plt-2015-03-25.xsd"


def D(value) -> Decimal:
    """Coerce a JSON value to Decimal (None/empty → 0)."""
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


def fmt(value) -> str:
    """Two-decimal string, as e-MTA expects for decimals="2" amounts."""
    return str(D(value).quantize(ROUND_2, rounding=ROUND_HALF_UP))


def esc(value: Any) -> str:
    """Escape XML special characters in a text value."""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _parse_date(value: Any) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _action(payment: Dict[str, Any]) -> str:
    return str(payment.get("action") or "R").upper()


def _country(payment: Dict[str, Any], key: str) -> Optional[str]:
    value = payment.get(key)
    return str(value).strip().upper() if value not in (None, "") else None


_PAYMENT_TYPES: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None


def payment_types() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """EMTA's payment-type matrix: code → A1 variant (none/EE/foreign) → what it allows."""
    global _PAYMENT_TYPES
    if _PAYMENT_TYPES is None:
        with open(PAYMENT_TYPES_PATH, encoding="utf-8") as f:
            _PAYMENT_TYPES = json.load(f)["types"]
    return _PAYMENT_TYPES


def a1_variant(payment: Dict[str, Any]) -> str:
    a1 = _country(payment, "a1_country")
    return "none" if a1 is None else ("EE" if a1 == HOME_COUNTRY else "foreign")


def payment_type_rules(payment: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The matrix row for this payment's type and A1 variant; None when EMTA's matrix has no such row."""
    return payment_types().get(str(payment.get("payment_type_code") or ""), {}).get(a1_variant(payment))


# --- Validation -------------------------------------------------------------------

class ValidationError(Exception):
    """Aggregates validation errors so the caller can show them all at once."""

    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def taxation_period(data: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """Return (year, month) of the file's taxation period.

    Explicit `taxation_period` ("YYYY-MM") wins; otherwise the month of the
    payment dates. None when it cannot be determined.
    """
    explicit = data.get("taxation_period")
    if explicit:
        try:
            year, month = str(explicit).split("-")
            return int(year), int(month)
        except ValueError:
            return None
    months = {
        (d.year, d.month)
        for d in (_parse_date(p.get("payment_date")) for p in data.get("payments") or [])
        if d is not None
    }
    if len(months) == 1:
        return months.pop()
    return None


CHECK_RATE_KEYS = ("social_tax", "income_tax", "unemployment_employee", "unemployment_employer")


def check_rates(prefix: str, p: Dict[str, Any], rules: Optional[Dict[str, Any]],
                errors: List[str]) -> Dict[str, Decimal]:
    """The rates the input states for this payment (check_rates), each checked.

    The payment-type matrix is binding where it states a rate: a stated social or
    income tax rate that differs from it is an error, not a replacement. A treaty
    rate must lie between 0 and the type's standard rate. Unemployment rates are
    not in the matrix, so a stated one (from the organisation's configuration)
    is used, within 0..1.
    """
    raw = p.get("check_rates")
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        errors.append(f"{prefix}: check_rates must be an object of rates")
        return {}
    treaty = bool(rules and rules.get("treaty_rate_allowed"))
    rates: Dict[str, Decimal] = {}
    for key, value in raw.items():
        if key not in CHECK_RATE_KEYS:
            errors.append(f"{prefix}: check_rates.{key} is not a rate this file checks "
                          f"({', '.join(CHECK_RATE_KEYS)})")
            continue
        try:
            rate = Decimal(str(value))
        except (InvalidOperation, ValueError):
            rate = None
        if rate is None or not rate.is_finite() or not Decimal("0") <= rate <= Decimal("1"):
            errors.append(f"{prefix}: check_rates.{key} {value!r} must be a rate between 0 and 1")
            continue
        matrix_key = {"social_tax": "social_tax_rate", "income_tax": "income_tax_rate"}.get(key)
        matrix = None if rules is None or matrix_key is None or rules.get(matrix_key) is None \
            else Decimal(str(rules[matrix_key]))
        if key == "income_tax" and treaty:
            ceiling = matrix if matrix is not None else Decimal("1")
            if rate > ceiling:
                errors.append(f"{prefix}: check_rates.income_tax {rate.normalize():f} is above the standard "
                              f"rate {ceiling.normalize():f} a treaty rate can replace")
                continue
        elif matrix is not None and rate != matrix:
            errors.append(f"{prefix}: check_rates.{key} {rate.normalize():f} differs from the matrix rate "
                          f"{matrix.normalize():f} for payment type {p.get('payment_type_code')}")
            continue
        rates[key] = rate
    return rates


def _rate(stated: Dict[str, Decimal], rules: Optional[Dict[str, Any]], key: str,
          matrix_key: str) -> Optional[Decimal]:
    """The rate to check a tax with; None when the payment type does not carry the tax.

    The matrix rate when the matrix states one (binding); otherwise the stated
    rate, else the default. A type the matrix says does not carry the tax is
    reported by _validate_payment_type, not checked here.
    """
    if rules is not None:
        value = rules.get(matrix_key)
        return None if value is None else Decimal(str(value))
    return stated.get(key, tax.CHECK_DEFAULTS[key])


def basic_exemption_cap(data: Dict[str, Any], errors: List[str]) -> Decimal:
    """Monthly maximum of the basic exemption per person: as the input states it, else the default."""
    stated = data.get("basic_exemption_monthly_max")
    default = tax.CHECK_DEFAULTS["basic_exemption_monthly_max"]
    if stated in (None, ""):
        return default
    try:
        cap = Decimal(str(stated))
    except (InvalidOperation, ValueError):
        cap = None
    if cap is None or not cap.is_finite() or cap <= 0:
        errors.append(f"basic_exemption_monthly_max {stated!r} must be a positive amount")
        return default
    return cap


def _pct(rate: Decimal) -> str:
    return f"{(rate * 100).normalize():f}%"


def _validate_amounts(prefix: str, p: Dict[str, Any], errors: List[str],
                      rules: Optional[Dict[str, Any]] = None) -> None:
    """Arithmetic checks mirroring EMTA KR_SM_*, KR_TK_*, KR_KOP_*, KR_MVT_08, KR_TM_4.

    The expected amounts come from ee_tax_math, the same functions
    calculate_payroll.py calculates with.
    """
    stated = check_rates(prefix, p, rules, errors)
    gross = D(p.get("gross"))
    if gross <= 0:
        errors.append(f"{prefix}: gross must be > 0 (refunds/TSD02 are not supported yet)")
        return
    for key, _code in TAX_FIELDS:
        if D(p.get(key)) < 0:
            errors.append(f"{prefix}: {key} must not be negative (KR_YLD_30)")

    social_tax = p.get("social_tax")
    social_rate = _rate(stated, rules, "social_tax", "social_tax_rate")
    if social_tax not in (None, "") and social_rate is not None:
        base = D(p.get("social_tax_base", gross))
        expected = tax.rate_amount(base, social_rate)
        if tax.differs(D(social_tax), expected):
            errors.append(
                f"{prefix}: social_tax {fmt(social_tax)} differs from "
                f"{fmt(base)} × {_pct(social_rate)} = {fmt(expected)} (KR_SM_04)"
            )

    for key, rule in (
        ("unemployment_employee", "KR_TK_3"),
        ("unemployment_employer", "KR_TTK_2"),
    ):
        amount = D(p.get(key))
        rate = stated.get(key, tax.CHECK_DEFAULTS[key])
        expected = tax.rate_amount(gross, rate)
        if amount and tax.differs(amount, expected):
            errors.append(
                f"{prefix}: {key} {fmt(amount)} differs from {fmt(gross)} × "
                f"{_pct(rate)} = {fmt(expected)} ({rule})"
            )

    pension, unemployment = D(p.get("pension")), D(p.get("unemployment_employee"))
    withheld = pension + unemployment
    room = tax.exemption_room(gross, pension, unemployment)
    exempt = sum((D(m.get("amount")) for m in p.get("tax_free_items") or []), Decimal("0"))
    if exempt > room:
        errors.append(
            f"{prefix}: tax-free amount {fmt(exempt)} exceeds gross − pension − "
            f"unemployment = {fmt(room)} (KR_MVT_08)"
        )

    income_tax = p.get("income_tax")
    treaty = bool(rules and rules.get("treaty_rate_allowed"))
    if treaty:
        # A tax-treaty rate replaces the standard one. It is checked only when the
        # input states the rate it used; otherwise EMTA checks it (KR_TM_3).
        income_rate = stated.get("income_tax")
    else:
        income_rate = _rate(stated, rules, "income_tax", "income_tax_rate")
    if income_tax not in (None, "") and income_rate is not None:
        expected = tax.income_tax(gross, pension, unemployment, exempt, income_rate)
        if tax.differs(D(income_tax), expected):
            errors.append(
                f"{prefix}: income_tax {fmt(income_tax)} differs from "
                f"({fmt(gross)} − {fmt(withheld)} − {fmt(exempt)}) × {_pct(income_rate)} = "
                f"{fmt(expected)} (KR_TM_4)"
            )


def _validate_countries(prefix: str, p: Dict[str, Any], errors: List[str]) -> None:
    """Country codes and the A1 / work-location pairing (KR_XBRL_VALJAMAKSED_15, KR_YLD2_06..09)."""
    for key, _role, _schema in COUNTRY_ROLES:
        value = _country(p, key)
        if value is not None and not (len(value) == 2 and value.isalpha()):
            errors.append(f"{prefix}: {key} must be a two-letter ISO country code, got {p.get(key)!r} "
                          "(KR_XBRL_VALJAMAKSED_15)")
    a1, work = _country(p, "a1_country"), _country(p, "work_country")
    if a1 is not None and work is None:
        errors.append(f"{prefix}: a1_country is set, so work_country is required (KR_YLD2_06)")
    if work is not None and work != HOME_COUNTRY and a1 is None:
        errors.append(f"{prefix}: work_country {work} is abroad, so a1_country is required (KR_YLD2_08)")
    if work is not None and work != HOME_COUNTRY and a1 not in (None, HOME_COUNTRY):
        errors.append(f"{prefix}: work_country {work} is abroad, so a1_country must be EE, got {a1} (KR_YLD2_07)")
    if a1 == HOME_COUNTRY and work == HOME_COUNTRY:
        errors.append(f"{prefix}: an Estonian A1 certificate is for work abroad; work_country cannot be EE (KR_YLD2_09)")


def _validate_payment_type(prefix: str, p: Dict[str, Any], rules: Optional[Dict[str, Any]],
                           errors: List[str]) -> None:
    """What EMTA's payment-type matrix allows for this type and A1 variant."""
    code = str(p.get("payment_type_code") or "")
    variants = payment_types().get(code)
    if not variants:
        return  # not a natural-person type in the matrix (legal persons, ship crew): EMTA checks it
    if rules is None:
        allowed = ", ".join(sorted(variants))
        errors.append(f"{prefix}: payment type {code} does not take an A1 certificate of "
                      f"{_country(p, 'a1_country')}; allowed A1 variants: {allowed} (KR_YLD2_02, KR_YLD2_03)")
        return
    for key, allowed_flag, rule in (
        ("pension", "pension", "KR_KOP_01"),
        ("unemployment_employee", "unemployment", "KR_TK_1"),
        ("unemployment_employer", "unemployment", "KR_TK_1"),
    ):
        if D(p.get(key)) and not rules[allowed_flag]:
            errors.append(f"{prefix}: payment type {code} ({rules['name']}) does not carry {key} ({rule})")
    if D(p.get("social_tax")) and rules["social_tax_rate"] is None:
        errors.append(f"{prefix}: payment type {code} ({rules['name']}) does not carry social tax (KR_SM_02)")
    if D(p.get("income_tax")) and rules["income_tax_rate"] is None:
        errors.append(f"{prefix}: payment type {code} ({rules['name']}) does not carry income tax (KR_TM_1)")
    if p.get("tax_free_items") and not rules["tax_free_income"]:
        errors.append(f"{prefix}: payment type {code} ({rules['name']}) does not allow tax-free income (KR_MVT_01)")
    stated = p.get("residency")
    if stated in RESIDENCIES and stated != rules["recipient"]:
        rule = "KR_VM_04" if rules["recipient"] == "non_resident" else "KR_VM_03"
        errors.append(f"{prefix}: payment type {code} is for {rules['recipient'].replace('_', '-')}s, "
                      f"but residency is {stated} ({rule})")
    residency = _country(p, "tax_residency_country")
    if residency is not None:
        if rules["recipient"] == "non_resident" and residency == HOME_COUNTRY:
            errors.append(f"{prefix}: payment type {code} is for non-residents, but tax_residency_country is EE (KR_VM_04)")
        if rules["recipient"] == "resident" and residency != HOME_COUNTRY:
            errors.append(f"{prefix}: payment type {code} is for residents, but tax_residency_country is "
                          f"{residency} (KR_VM_03)")
    expected_work = rules["work_country"]
    work = _country(p, "work_country")
    if expected_work == "EE" and work not in (None, HOME_COUNTRY):
        errors.append(f"{prefix}: with a foreign A1 certificate the work is in Estonia; work_country must be EE")


def validate(data: Dict[str, Any]) -> List[str]:
    """Return every pre-check failure; an empty list means the file can be written."""
    errors: List[str] = []
    if not data.get("regcode"):
        errors.append("regcode is required")
    payments = data.get("payments") or []
    if not payments:
        errors.append("at least one payment is required")
        return errors

    period = taxation_period(data)
    if period is None:
        errors.append(
            "taxation period cannot be determined: all payment dates must fall in one "
            "calendar month, or set taxation_period (KR_VALIDATE_XBRL_FILE_7)"
        )

    seen: Dict[Tuple[str, str], int] = {}
    exemption_by_person: Dict[str, List[Decimal]] = defaultdict(list)
    for i, p in enumerate(payments):
        line_id = p.get("line_id")
        prefix = f"payments[{i}]({line_id or '?'})"
        section = p.get("section", DEFAULT_SECTION)
        action = _action(p)

        if not line_id:
            errors.append(f"{prefix}: line_id is required (KR_XBRL_VALJAMAKSED_1)")
        else:
            key = (section, str(line_id))
            if key in seen:
                errors.append(
                    f"{prefix}: line_id repeats payments[{seen[key]}] in {section} "
                    "(KR_XBRL_VALJAMAKSED_2)"
                )
            seen[key] = i
        if section not in SECTIONS:
            errors.append(f"{prefix}: section must be one of {', '.join(SECTIONS)}")
        if action not in ACTIONS:
            errors.append(f"{prefix}: action must be R, M or T (KR_XBRL_VALJAMAKSED_3)")
            continue
        if action == "T":
            continue  # a cancellation carries only the line id

        if not p.get("payment_type_code"):
            errors.append(f"{prefix}: payment_type_code is required (KR_XBRL_VALJAMAKSED_7)")
        if not p.get("recipient_code"):
            errors.append(f"{prefix}: recipient_code is required (KR_XBRL_VALJAMAKSED_12)")
        code_type = p.get("recipient_code_type", "ISIKUKOOD")
        if code_type not in CODE_TYPES:
            errors.append(f"{prefix}: recipient_code_type {code_type} is not supported yet "
                          f"(supported: {', '.join(CODE_TYPES)})")
        elif code_type in UNPREFIXED_CODE_TYPES and p.get("recipient_country"):
            errors.append(f"{prefix}: an {code_type} is sent as EMTA issued it; recipient_country "
                          "applies only to personal codes")

        # Missing tax data is an error, never a default: a guessed residency or
        # exemption files the wrong tax under the company's name.
        stated = p.get("residency")
        if stated not in RESIDENCIES:
            errors.append(f"{prefix}: residency is required ('resident' or 'non_resident', "
                          "from the employee's tax-filing data; it is never assumed)")
        else:
            country = _country(p, "tax_residency_country")
            if stated == "resident" and country not in (None, HOME_COUNTRY):
                errors.append(f"{prefix}: residency is resident, but tax_residency_country is {country}")
            if stated == "non_resident" and country == HOME_COUNTRY:
                errors.append(f"{prefix}: residency is non_resident, but tax_residency_country is EE")
        if not isinstance(p.get("tax_free_items"), list):
            errors.append(f"{prefix}: tax_free_items is required: the exemptions the person applied "
                          "for, or [] for none (the basic exemption is never assumed)")

        paid = _parse_date(p.get("payment_date"))
        if paid is None:
            errors.append(f"{prefix}: payment_date (YYYY-MM-DD) is required (KR_YLD_11)")
        elif period is not None and (paid.year, paid.month) != period:
            errors.append(
                f"{prefix}: payment_date {paid} is outside the taxation period "
                f"{period[0]}-{period[1]:02d} (KR_XBRL_VALJAMAKSED_17)"
            )
        calculated = _parse_date(p.get("calculation_date"))
        if calculated is None:
            errors.append(f"{prefix}: calculation_date (YYYY-MM-DD) is required (KR_XBRL_VALJAMAKSED_16)")
        elif paid is not None and calculated > paid:
            errors.append(
                f"{prefix}: calculation_date {calculated} is after payment_date {paid} (KR_YLD_25)"
            )

        rules = payment_type_rules(p)
        _validate_countries(prefix, p, errors)
        _validate_payment_type(prefix, p, rules, errors)
        _validate_amounts(prefix, p, errors, rules)
        for item in p.get("tax_free_items") or []:
            if str(item.get("code")) == "610":
                exemption_by_person[str(p.get("recipient_code"))].append(D(item.get("amount")))

    cap = basic_exemption_cap(data, errors)
    for person, amounts in exemption_by_person.items():
        total = tax.exemption_total_over_cap(amounts, cap)
        if total is not None:
            errors.append(
                f"recipient {person}: basic exemption MVT_610 {fmt(total)} exceeds the monthly "
                f"maximum {fmt(cap)} (KR_KOOND_02)"
            )
    return errors


# --- XML rendering ---------------------------------------------------------------

def _elem(name: str, value: Any, indent: str, attrs: str = 'contextRef="now"') -> str:
    return f"{indent}<{name} {attrs}>{esc(value)}</{name}>"


def _amount(name: str, value: Any, indent: str) -> str:
    return f'{indent}<{name} contextRef="now" decimals="2" unitRef="eur">{fmt(value)}</{name}>'


def _render_payment(p: Dict[str, Any], counter: int, indent: str) -> List[str]:
    i1, i2, i3 = indent + "    ", indent + "        ", indent + "            "
    out = [f"{indent}<gl-cor:entryDetail>"]
    out.append(_elem("gl-cor:lineNumber", p["line_id"], i1))
    out.append(_elem("gl-cor:lineNumberCounter", counter, i1, 'contextRef="now" unitRef="NotUsed"'))
    action = _action(p)

    out.append(f"{i1}<gl-cor:account>")
    sub_ids = [] if action == "T" else [(p["payment_type_code"], PAYMENT_TYPE_SCHEMA)]
    sub_ids.append((action, ACTION_SCHEMA))
    for sub_id, sub_type in sub_ids:
        out.append(f"{i2}<gl-cor:accountSub>")
        out.append(_elem("gl-cor:accountSubID", sub_id, i3))
        out.append(_elem("gl-cor:accountSubType", sub_type, i3))
        out.append(f"{i2}</gl-cor:accountSub>")
    if action != "T":
        # Country roles, as in EMTA's examples: the country, its classifier, and the role it plays.
        i4 = i3 + "    "
        for key, role, country_schema in COUNTRY_ROLES:
            country = _country(p, key)
            if country is None:
                continue
            out.append(f"{i2}<gl-cor:accountSub>")
            out.append(_elem("gl-cor:accountSubID", country, i3))
            out.append(_elem("gl-cor:accountSubType", country_schema, i3))
            out.append(f"{i3}<gl-cor:segmentParentTuple>")
            out.append(_elem("gl-cor:parentSubaccountCode", role, i4))
            out.append(_elem("gl-cor:parentSubaccountType", COUNTRY_ROLE_SCHEMA, i4))
            out.append(f"{i3}</gl-cor:segmentParentTuple>")
            out.append(f"{i2}</gl-cor:accountSub>")
    out.append(f"{i1}</gl-cor:account>")
    if action == "T":
        out.append(f"{indent}</gl-cor:entryDetail>")
        return out

    gross = D(p["gross"])
    out.append(_amount("gl-cor:amount", gross, i1))
    code_type = p.get("recipient_code_type", "ISIKUKOOD")
    if code_type in UNPREFIXED_CODE_TYPES:
        identifier = str(p["recipient_code"])
    else:
        identifier = f"{p.get('recipient_country') or HOME_COUNTRY}{p['recipient_code']}"
    out.append(f"{i1}<gl-cor:identifierReference>")
    out.append(_elem("gl-cor:identifierCode", identifier, i2))
    out.append(_elem("gl-cor:identifierDescription", code_type, i2))
    out.append(f"{i1}</gl-cor:identifierReference>")
    out.append(_elem("gl-cor:documentDate", p["payment_date"], i1))

    out.append(f"{i1}<gl-bus:measurable>")
    out.append(_elem("gl-bus:measurableID", CALCULATION_EVENT, i2))
    out.append(_elem("gl-bus:measurableIDSchema", EVENT_SCHEMA, i2))
    out.append(_elem("gl-bus:measurableStartDateTime", p["calculation_date"], i2))
    out.append(f"{i1}</gl-bus:measurable>")

    measurables = [(f"MVT_{m['code']}", m["amount"]) for m in p.get("tax_free_items") or []]
    if p.get("social_tax") not in (None, "") and D(p.get("social_tax")) != 0:
        measurables.append(("TSD_SMVM", p.get("social_tax_base", gross)))
    for description, quantity in measurables:
        out.append(f"{i1}<gl-bus:measurable>")
        out.append(_elem("gl-bus:measurableDescription", description, i2))
        out.append(_amount("gl-bus:measurableQuantity", quantity, i2))
        out.append(f"{i1}</gl-bus:measurable>")

    for key, tax_code in TAX_FIELDS:
        amount = p.get(key)
        if amount in (None, "") or D(amount) == 0:
            continue
        out.append(f"{i1}<gl-cor:taxes>")
        out.append(_amount("gl-cor:taxAmount", amount, i2))
        out.append(_elem("gl-cor:taxCode", tax_code, i2))
        out.append(f"{i1}</gl-cor:taxes>")
    out.append(f"{indent}</gl-cor:entryDetail>")
    return out


def generate_tsd_apa(data: Dict[str, Any]) -> str:
    """Render the XBRL GL payments file as a string. Call validate() first."""
    regcode = str(data["regcode"])
    year, month = taxation_period(data)
    created = (
        datetime.fromisoformat(data["created_at"]) if data.get("created_at") else datetime.now()
    )
    creation_date = created.date().isoformat()
    unique_id = data.get("file_id") or (
        f"{regcode}-{created.strftime('%Y-%m-%dT%H:%M:%S')}:{created.microsecond // 1000:03d}"
    )
    period_start = date(year, month, 1).isoformat()
    period_end = date(year, month, calendar.monthrange(year, month)[1]).isoformat()

    ns = "\n".join(f'    xmlns:{prefix}="{uri}"' for prefix, uri in NAMESPACES)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append(f'<xbrli:xbrl {ns.strip()}\n    xsi:schemaLocation="{SCHEMA_LOCATION}">')
    lines.append(
        f'    <xbrll:schemaRef xlink:href="{SCHEMA_REF}" '
        'xlink:arcrole="http://www.w3.org/1999/xlink/properties/linkbase" xlink:type="simple"/>'
    )
    lines += [
        '    <xbrli:context id="now">',
        "        <xbrli:entity>",
        f'            <xbrli:identifier scheme="http://www.ariregister.rik.ee">{esc(regcode)}</xbrli:identifier>',
        "        </xbrli:entity>",
        "        <xbrli:period>",
        f"            <xbrli:instant>{creation_date}</xbrli:instant>",
        "        </xbrli:period>",
        "    </xbrli:context>",
        '    <xbrli:unit id="eur">',
        "        <xbrli:measure>iso4217:EUR</xbrli:measure>",
        "    </xbrli:unit>",
        '    <xbrli:unit id="NotUsed">',
        "        <xbrli:measure>pure</xbrli:measure>",
        "    </xbrli:unit>",
        "    <gl-cor:accountingEntries>",
        "        <gl-cor:documentInfo>",
    ]
    i3 = "            "
    lines.append(_elem("gl-cor:entriesType", "other", i3))
    lines.append(_elem("gl-cor:uniqueID", unique_id, i3))
    lines.append(_elem("gl-cor:language", "iso639:et", i3))
    lines.append(_elem("gl-cor:creationDate", creation_date, i3))
    lines.append(_elem("gl-bus:creator", data.get("creator") or "Arfiti", i3))
    lines.append(_elem("gl-cor:entriesComment", ENTRIES_COMMENT, i3))
    lines.append(_elem("gl-cor:periodCoveredStart", period_start, i3))
    lines.append(_elem("gl-cor:periodCoveredEnd", period_end, i3))
    lines.append(_elem("gl-bus:sourceApplication", data.get("source_application") or "Arfiti ERP", i3))
    lines.append(_elem("gl-muc:defaultCurrency", "iso4217:eur", i3))
    lines += [
        "        </gl-cor:documentInfo>",
        "        <gl-cor:entityInformation>",
        "            <gl-bus:organizationIdentifiers>",
    ]
    lines.append(_elem("gl-bus:organizationIdentifier", regcode, "                "))
    lines.append(_elem("gl-bus:organizationDescription", "ARIREGISTRIKOOD", "                "))
    lines += ["            </gl-bus:organizationIdentifiers>", "        </gl-cor:entityInformation>"]

    by_section: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in data["payments"]:
        by_section[p.get("section", DEFAULT_SECTION)].append(p)
    for section in SECTIONS:
        if not by_section.get(section):
            continue
        lines.append("        <gl-cor:entryHeader>")
        lines.append(_elem("gl-cor:entryNumber", section, i3))
        for counter, p in enumerate(by_section[section], start=1):
            lines.extend(_render_payment(p, counter, i3))
        lines.append("        </gl-cor:entryHeader>")

    lines += ["    </gl-cor:accountingEntries>", "</xbrli:xbrl>"]
    return "\n".join(lines) + "\n"


def totals(data: Dict[str, Any]) -> Dict[str, Decimal]:
    """Sum the tax amounts of added/modified payments (what e-MTA rolls into the TSD)."""
    sums = {code: Decimal("0") for _key, code in TAX_FIELDS}
    for p in data.get("payments") or []:
        if _action(p) == "T":
            continue
        for key, code in TAX_FIELDS:
            sums[code] += D(p.get(key))
    sums["TOTAL"] = sum((sums[code] for _key, code in TAX_FIELDS), Decimal("0"))
    return sums


def write_tsd_apa(data: Dict[str, Any], output_dir: Path) -> Path:
    errors = validate(data)
    if errors:
        raise ValidationError(errors)
    xml = generate_tsd_apa(data)
    year, month = taxation_period(data)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"APA_TSD_{data['regcode']}_{year:04d}-{month:02d}.xml"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(xml)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the Estonian data-based TSD (APA) XBRL GL file")
    parser.add_argument("--input", required=True, help="Path to input JSON (see input_schema_tsd_apa.json)")
    parser.add_argument("--output", default=".", help="Output directory (default: current)")
    args = parser.parse_args()

    with open(args.input, encoding="utf-8") as f:
        data = json.load(f)
    try:
        path = write_tsd_apa(data, Path(args.output))
    except ValidationError as e:
        print("VALIDATION ERRORS:", file=sys.stderr)
        for err in e.errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)

    year, month = taxation_period(data)
    sums = totals(data)
    print(f"Generated: {path}")
    print(f"Taxation period: {year}-{month:02d} (month of the payment date)")
    for _key, code in TAX_FIELDS:
        print(f"  {code:8} {fmt(sums[code])}")
    print(f"  TOTAL    {fmt(sums['TOTAL'])}")
    print("Upload: e-MTA → TSD → Väljamaksed → Veel tegevusi → Impordi XML/ZIP-failist (XBRL)")
    print(f"Filing and payment deadline: 10th of the month after {year}-{month:02d}")


if __name__ == "__main__":
    main()
