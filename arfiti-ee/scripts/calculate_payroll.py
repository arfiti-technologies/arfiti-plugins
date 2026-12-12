#!/usr/bin/env python3
"""calculate_payroll.py — every Estonian payroll tax figure, calculated by a script.

The agent collects facts from the records and from the person; this script
produces every amount: funded pension, unemployment insurance (employee and
employer), tax-free income used, income tax, social tax, voluntary deductions
and net pay. From one input it writes

  - the `payroll_run.submit_calculation` payload (what the books carry),
  - the input of generate_tsd_apa.py (what the TSD declares), checked with that
    generator's own validation, so the books and the declaration hold the same
    figures,
  - a summary table and a trace: for each figure, the formula with the actual
    numbers and where the rate came from.

Rates and limits are not written here. They come from where they are configured:
  - EMTA's payment-type matrix (schemas/apa-tsd/payment_types.json): which taxes
    a payment type carries, its social tax and income tax rates, whether a
    treaty rate may replace the income tax rate, whether tax-free income may be
    declared on it;
  - the organisation's `payroll_tax_jurisdiction` rows, passed in as the query
    returned them: unemployment insurance rates (`unemployment`), the monthly
    minimum social tax base (`social.minimum_wage_base`) and the monthly maximum
    of the general basic exemption (`income.metadata.basic_exemption`). Where a
    row also states an income or social tax rate, it must equal the matrix rate.

Where the records do not answer, the script stops with every open question at
once instead of filling in a value (exit code 3). It never assumes a residency,
a funded-pension rate, whether unemployment insurance applies, a tax-free amount
or how it is split, a social tax base below the minimum, a treaty rate, or a
payment type.

Usage:
    python3 calculate_payroll.py --input facts.json --output result.json \
        [--payload-output submit_calculation.json] [--tsd-output tsd_apa.json]

Exit codes: 0 calculated; 1 input error; 3 stopped with questions for a person.
Input format: input_schema_payroll.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import OrderedDict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ee_tax_math as tax  # noqa: E402  (the arithmetic, shared with the TSD generator's check)
import generate_tsd_apa as apa  # noqa: E402  (same folder: one matrix, one TSD validation)

CALCULATOR = "arfiti-ee/scripts/calculate_payroll.py"
ZERO = tax.ZERO
HOME_COUNTRY = "EE"
#: The general basic exemption: the only tax-free code with a configured monthly cap.
BASIC_EXEMPTION_CODE = "610"
#: Funded pension (II pillar) rates a person can have chosen; 0 = not contributing.
#: The person's own rate is always an input; this only rejects a mistyped one.
FUNDED_PENSION_RATES = (Decimal("0"), Decimal("0.02"), Decimal("0.04"), Decimal("0.06"))
RESIDENCIES = ("resident", "non_resident")
CALCULATION_METHODS = ("fixed", "percentage", "per_hour", "none")

EXIT_OK, EXIT_ERROR, EXIT_STOP = 0, 1, 3

STOP_QUESTIONS = {
    "STOP-RESIDENCY": "The person's tax residency is not recorded. Is the person an Estonian tax resident or a non-resident?",
    "STOP-PENSION-RATE": "The person's funded-pension (II pillar) rate is not recorded. Is it 0, 2, 4 or 6 percent? It is the person's own choice and is never assumed.",
    "STOP-UNEMPLOYMENT": "Whether unemployment insurance applies to this person is not recorded (it stops at old-age pension age and in other cases). Does it apply?",
    "STOP-EXEMPTION": "The tax-free income the person applied for with this employer is not recorded. How much, under which code, or none? The basic exemption is never assumed.",
    "STOP-EXEMPTION-USED": "The person applied for the full monthly basic exemption, but how much of it earlier payments this month (another payroll run or file from this employer) already used is not recorded. How much, or 0?",
    "STOP-EXEMPTION-SPLIT": "The person has tax-free income and more than one payment this month that can carry it. How much goes on each payment?",
    "STOP-SOCIAL-MINIMUM": "The person's gross pay this month is below the monthly minimum base for social tax. Whether the minimum applies depends on the person's circumstances. What social tax base should each payment use?",
    "STOP-TREATY-RATE": "This payment type may carry a tax-treaty rate instead of the standard income tax rate. What income tax rate applies?",
    "STOP-UNKNOWN-TYPE": "The payment type is not in EMTA's payment-type matrix for natural persons (or not with this A1 certificate). Which payment type is it?",
    "STOP-RATE-MISSING": "A rate or limit this payment needs is not configured in the organisation's payroll_tax_jurisdiction rows for the payment date. Configure it (or confirm the value) before calculating.",
    "STOP-RATE-CONFLICT": "A configured payroll_tax_jurisdiction rate differs from the rate in EMTA's payment-type matrix for this payment type. Which is right? The TSD is checked against the matrix.",
    "STOP-DEDUCTION": "A voluntary deduction cannot be calculated from the records. See the detail and say how it should be handled.",
}


class StopPoint(Exception):
    """Decisions only a person can make; carries every open question at once."""

    def __init__(self, stops: List[Dict[str, Any]]):
        super().__init__("; ".join(f"{s['where']}: {s['code']}" for s in stops))
        self.stops = stops


class CalculationError(Exception):
    """Input that is wrong rather than incomplete; carries every error at once."""

    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


# --- small helpers -------------------------------------------------------------

def D(value: Any) -> Decimal:
    """Exact Decimal of a JSON number or string (never via binary float arithmetic)."""
    return Decimal(str(value))


#: Round to the cent, half up: the rounding e-MTA and the ledger use (ee_tax_math).
money = tax.money


def s(value: Decimal) -> str:
    """Plain decimal string for traces: 700.00 → "700", 0.0160 → "0.016" (no exponent)."""
    return f"{value.normalize():f}"


def m(value: Decimal) -> str:
    """Two-decimal money string for the submit_calculation payload."""
    return f"{money(value):.2f}"


def pct(rate: Decimal) -> str:
    return f"{s(rate * 100)}%"


def _date(value: Any) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _decimal_or_none(value: Any, where: str, field: str, errors: List[str]) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return D(value)
    except (InvalidOperation, ValueError):
        errors.append(f"{where}: {field} {value!r} is not a number")
        return None


def pension_rate_of(value: Any) -> Optional[Decimal]:
    """0.02, "0.02" or the tax-settings tier "2%" → Decimal("0.02"); None when not recorded."""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if text.endswith("%"):
        return D(text[:-1].strip()) / 100
    return D(text)


# --- rates from payroll_tax_jurisdiction rows ------------------------------------

class Rates:
    """The jurisdiction rows in force on one date, keyed by tax_type.

    Of several rows of one tax_type in force on the date, the one with the
    latest effective_from applies (an earlier row left without an end date is
    superseded); two in force from the same date are ambiguous and refused,
    unless a later row supersedes both. The verdict does not depend on the
    order the rows arrive in.
    """

    def __init__(self, rows: List[Dict[str, Any]], on: date):
        self.on = on
        self.by_type: Dict[str, Dict[str, Any]] = {}
        starts: Dict[str, date] = {}
        ties: Dict[str, date] = {}
        for row in rows:
            if row.get("is_active") is False:
                continue
            if row.get("country_code") not in (None, "", HOME_COUNTRY):
                continue
            start, end = _date(row.get("effective_from")), _date(row.get("effective_to"))
            if start is not None and start > on:
                continue
            if end is not None and end < on:
                continue
            tax_type = str(row.get("tax_type") or "")
            start = start or date.min
            if tax_type in self.by_type:
                if start == starts[tax_type]:
                    ties[tax_type] = start
                    continue
                if start < starts[tax_type]:
                    continue
            self.by_type[tax_type], starts[tax_type] = row, start
        # A tie counts only when it is between the rows that apply, not rows a later one replaced.
        self.ambiguous: List[str] = sorted(t for t, tied in ties.items() if tied == starts[t])

    def value(self, tax_type: str, field: str) -> Tuple[Optional[Decimal], str]:
        """(value, source) of one field; value None when the row or field is not configured."""
        row = self.by_type.get(tax_type)
        source = f"payroll_tax_jurisdiction {tax_type}"
        if row is None:
            return None, source
        if row.get("id") is not None:
            source += f" (id {row['id']})"
        if field.startswith("metadata."):
            raw = (row.get("metadata") or {}).get(field.split(".", 1)[1])
        else:
            raw = row.get(field)
        if raw is None or raw == "":
            return None, source
        return D(raw), f"{source}.{field}"


# --- the calculation --------------------------------------------------------------

class Calculator:
    def __init__(self, facts: Dict[str, Any], types: Optional[Dict[str, Any]] = None):
        self.facts = facts
        self.types = types if types is not None else apa.payment_types()
        self.rows = facts.get("payroll_tax_jurisdictions")
        self.run_id = facts.get("payroll_run_id")
        self.stops: List[Dict[str, Any]] = []
        self.errors: List[str] = []
        self.trace: List[Dict[str, Any]] = []
        self._rates: Dict[date, Rates] = {}

    def standard_rate(self, key: str) -> Optional[Decimal]:
        """The rate most payment types in the matrix carry: the one a jurisdiction row describes.

        A type with its own rate (10% income tax, 13% social tax) is not compared
        with the row; the matrix alone decides it.
        """
        counts: Dict[Decimal, int] = {}
        for variants in self.types.values():
            for row in variants.values():
                if row.get(key) is not None:
                    rate = D(row[key])
                    counts[rate] = counts.get(rate, 0) + 1
        return max(counts, key=lambda r: (counts[r], r)) if counts else None

    # -- recording --
    def stop(self, code: str, where: str, employee: Dict[str, Any], detail: str = "") -> None:
        entry = {"code": code, "where": where, "employee_id": employee.get("employee_id"),
                 "question": STOP_QUESTIONS[code]}
        if employee.get("name"):
            entry["name"] = employee["name"]
        if detail:
            entry["detail"] = detail
        if entry not in self.stops:
            self.stops.append(entry)

    def note(self, where: str, figure: str, value: Decimal, formula: str, source: str) -> None:
        self.trace.append({"where": where, "figure": figure, "value": f"{value:.2f}",
                           "formula": formula, "source": source})

    def rates_on(self, on: date) -> Rates:
        if on not in self._rates:
            self._rates[on] = Rates(self.rows or [], on)
            for tax_type in sorted(set(self._rates[on].ambiguous)):
                self.errors.append(f"two active payroll_tax_jurisdiction rows of tax_type {tax_type!r} "
                                   f"take effect on the same date and are in force on {on}; keep one")
        return self._rates[on]

    # -- entry point --
    def run(self) -> Dict[str, Any]:
        if not isinstance(self.rows, list):
            self.errors.append("payroll_tax_jurisdictions is required: the rows "
                               "query('payroll_tax_jurisdiction', {country_code: 'EE', is_active: true}) returned")
        if not isinstance(self.run_id, int) or isinstance(self.run_id, bool) or self.run_id <= 0:
            self.errors.append("payroll_run_id is required: the id of the payroll run being calculated "
                               "(submit_calculation refuses a payload without it)")
        employees = self.facts.get("employees")
        if not isinstance(employees, list) or not employees:
            self.errors.append("employees is required: one entry per employee in the payroll run")
            raise CalculationError(self.errors)
        seen_ids = set()
        results = []
        for index, employee in enumerate(employees):
            eid = employee.get("employee_id")
            if eid in seen_ids:
                self.errors.append(f"employees[{index}]: employee_id {eid} appears twice; "
                                   "put all of a person's payments in one entry")
            seen_ids.add(eid)
            results.append(self.employee(index, employee))
        self.check_basic_exemption_cap(employees, results)
        if self.errors:
            raise CalculationError(self.errors)
        if self.stops:
            raise StopPoint(self.stops)
        return self.assemble(employees, results)

    def employee(self, index: int, e: Dict[str, Any]) -> Dict[str, Any]:
        eid = e.get("employee_id")
        who = f"employee {eid}" if eid is not None else f"employees[{index}]"
        if not isinstance(eid, int) or eid <= 0:
            self.errors.append(f"{who}: employee_id must be a positive integer")
        payments = e.get("payments")
        if not isinstance(payments, list) or not payments:
            self.errors.append(f"{who}: payments is required: at least one payment with its gross amount")
            return {"payments": [], "deductions": []}

        residency = e.get("residency")
        if residency not in RESIDENCIES:
            self.stop("STOP-RESIDENCY", who, e)

        live = [p for p in payments if str(p.get("action") or "R").upper() != "T"]
        if not live:
            self.errors.append(f"{who}: every payment is a cancellation (T); nothing to calculate")

        # Payment-type rows from EMTA's matrix
        rows: List[Optional[Dict[str, Any]]] = []
        for i, p in enumerate(payments):
            where = self.where(e, p, i)
            if str(p.get("action") or "R").upper() == "T":
                rows.append(None)
                continue
            row = self.types.get(str(p.get("payment_type_code") or ""), {}).get(apa.a1_variant(p))
            if row is None:
                self.stop("STOP-UNKNOWN-TYPE", where, e,
                          f"payment_type_code {p.get('payment_type_code')!r}, A1 variant {apa.a1_variant(p)}")
            elif residency in RESIDENCIES and residency != row["recipient"]:
                self.errors.append(f"{where}: payment type {p.get('payment_type_code')} ({row['name']}) is for "
                                   f"{row['recipient'].replace('_', '-')}s, but residency is {residency} "
                                   f"(KR_VM_03/KR_VM_04)")
            rows.append(row)

        # Person-level facts, asked for only where a payment needs them
        pension_rate = None
        if any(r and r["pension"] for r in rows):
            try:
                pension_rate = pension_rate_of(e.get("pension_rate"))
            except (InvalidOperation, ValueError):
                pension_rate = Decimal("-1")  # reported just below as not a valid rate
            if pension_rate is None:
                self.stop("STOP-PENSION-RATE", who, e)
            elif pension_rate not in FUNDED_PENSION_RATES:
                self.errors.append(f"{who}: pension_rate {e.get('pension_rate')!r} is not one of 0, 2%, 4%, 6%")
                pension_rate = None
        unemployment = None
        if any(r and r["unemployment"] for r in rows):
            unemployment = e.get("unemployment_applies")
            if not isinstance(unemployment, bool):
                self.stop("STOP-UNEMPLOYMENT", who, e)
                unemployment = None

        exemptions = self.exemptions_per_payment(who, e, payments, rows)
        exemption_used = self.exemption_used(who, e, exemptions)

        # Social tax minimum: judged on the person's gross on payments that carry social tax
        social_gross = sum((D(p["gross"]) for p, r in zip(payments, rows)
                            if r and r["social_tax_rate"] is not None and self.gross_ok(p)), ZERO)

        out_payments = []
        for i, (p, row) in enumerate(zip(payments, rows)):
            out_payments.append(self.payment(e, i, p, row, pension_rate, unemployment,
                                             exemptions[i], social_gross, exemption_used))

        gross_total = sum((x["gross"] for x in out_payments if x.get("gross") is not None), ZERO)
        deductions = self.deductions(who, e, gross_total)
        return {"payments": out_payments, "deductions": deductions, "residency": residency,
                "pension_rate": pension_rate, "unemployment_applies": unemployment,
                "exemption_used": exemption_used}

    def exemption_used(self, who: str, e: Dict[str, Any], exemptions: List[List[Dict[str, Any]]]) -> Optional[Decimal]:
        """Basic exemption (610) earlier payments this month already used; required with full_monthly."""
        value = e.get("basic_exemption_used_this_month")
        full = any(item.get("full_monthly") is True for items in exemptions for item in items
                   if isinstance(item, dict))
        if value in (None, ""):
            if full:
                self.stop("STOP-EXEMPTION-USED", who, e)
            return None
        used = _decimal_or_none(value, who, "basic_exemption_used_this_month", self.errors)
        if used is not None and (used < 0 or money(used) != used):
            self.errors.append(f"{who}: basic_exemption_used_this_month {value} must be ≥ 0 with two decimals")
            return None
        return used

    def line_id(self, e: Dict[str, Any], p: Dict[str, Any], count: int) -> Optional[str]:
        """The payment's TSD line id: as given, else Payroll-<run>-E<employee> for a person's only payment."""
        if p.get("line_id"):
            return str(p["line_id"])
        if count == 1 and self.run_id is not None:
            return f"Payroll-{self.run_id}-E{e.get('employee_id')}"
        return None

    def where(self, e: Dict[str, Any], p: Dict[str, Any], i: int) -> str:
        return f"employee {e.get('employee_id')} payment {p.get('line_id') or i + 1}"

    def gross_ok(self, p: Dict[str, Any]) -> bool:
        try:
            return D(p.get("gross")) > 0
        except (InvalidOperation, ValueError, TypeError):
            return False

    def exemptions_per_payment(self, who: str, e: Dict[str, Any], payments: List[Dict[str, Any]],
                               rows: List[Optional[Dict[str, Any]]]) -> List[List[Dict[str, Any]]]:
        """The tax-free items each payment carries, as stated; never assumed, never split by the script."""
        result: List[List[Dict[str, Any]]] = [[] for _ in payments]
        eligible = [i for i, r in enumerate(rows) if r and r["tax_free_income"]]
        person_level = e.get("tax_free_income")
        per_payment = [i for i, p in enumerate(payments) if p.get("tax_free_items") is not None]
        if person_level is not None and per_payment:
            self.errors.append(f"{who}: state tax-free income either for the person (tax_free_income) "
                               "or on each payment (tax_free_items), not both")
            return result
        if per_payment:
            for i, p in enumerate(payments):
                items = p.get("tax_free_items")
                if i in eligible and not isinstance(items, list):
                    self.stop("STOP-EXEMPTION", self.where(e, p, i), e)
                elif isinstance(items, list):
                    result[i] = items
            return result
        if person_level is None:
            if eligible:
                self.stop("STOP-EXEMPTION", who, e)
            return result
        if not isinstance(person_level, list):
            self.errors.append(f"{who}: tax_free_income must be a list of {{code, amount}} items, or [] for none")
            return result
        if not person_level:
            return result
        if len(eligible) > 1:
            self.stop("STOP-EXEMPTION-SPLIT", who, e,
                      f"{len(eligible)} payments can carry tax-free income")
            return result
        if not eligible:
            unclassified = any(r is None and str(p.get("action") or "R").upper() != "T"
                               for p, r in zip(payments, rows))
            if not unclassified:  # an unknown type already stops with its own question
                self.errors.append(f"{who}: tax-free income is stated, but no payment's type allows it (KR_MVT_01)")
            return result
        result[eligible[0]] = person_level
        return result

    def payment(self, e: Dict[str, Any], i: int, p: Dict[str, Any], row: Optional[Dict[str, Any]],
                pension_rate: Optional[Decimal], unemployment: Optional[bool],
                items: List[Dict[str, Any]], social_gross: Decimal,
                exemption_used: Optional[Decimal] = None) -> Dict[str, Any]:
        where = self.where(e, p, i)
        out: Dict[str, Any] = {"source": p, "row": row, "where": where}
        if str(p.get("action") or "R").upper() == "T":
            out["cancel"] = True
            return out
        if p.get("gross") in (None, ""):
            self.errors.append(f"{where}: gross is required")
            return out
        gross = _decimal_or_none(p.get("gross"), where, "gross", self.errors)
        if gross is None:
            return out
        if gross <= 0:
            self.errors.append(f"{where}: gross must be positive (refunds are not calculated here)")
            return out
        if money(gross) != gross:
            self.errors.append(f"{where}: gross {p.get('gross')} has more than two decimals")
        out["gross"] = gross
        if row is None:
            return out

        on = _date(p.get("payment_date")) or _date(self.facts.get("pay_date"))
        if on is None:
            self.errors.append(f"{where}: payment_date (or the run's pay_date) is required to pick the rates in force")
            return out
        rates = self.rates_on(on)
        code = str(p.get("payment_type_code"))
        type_source = f"payment_types.json type {code} ({apa.a1_variant(p)})"

        # Funded pension (II pillar)
        pension = ZERO
        if row["pension"] and pension_rate is not None:
            pension = tax.rate_amount(gross, pension_rate)
            if pension_rate:
                self.note(where, "pension", pension, f"{s(gross)} × {pct(pension_rate)} = {pension:.2f}",
                          "the person's funded-pension rate")
        out["pension"] = pension

        # Unemployment insurance
        unemp_ee = unemp_er = ZERO
        out["unemployment_rates"] = None
        check_rates: Dict[str, Decimal] = {}
        out["check_rates"] = check_rates
        if row["unemployment"] and unemployment:
            ee_rate, ee_src = rates.value("unemployment", "employee_rate")
            er_rate, er_src = rates.value("unemployment", "employer_rate")
            if ee_rate is None or er_rate is None:
                self.stop("STOP-RATE-MISSING", where, e, f"unemployment employee_rate/employer_rate on {on}")
            else:
                unemp_ee, unemp_er = tax.rate_amount(gross, ee_rate), tax.rate_amount(gross, er_rate)
                check_rates["unemployment_employee"], check_rates["unemployment_employer"] = ee_rate, er_rate
                self.note(where, "unemployment_employee", unemp_ee,
                          f"{s(gross)} × {pct(ee_rate)} = {unemp_ee:.2f}", ee_src)
                self.note(where, "unemployment_employer", unemp_er,
                          f"{s(gross)} × {pct(er_rate)} = {unemp_er:.2f}", er_src)
                out["unemployment_rates"] = (ee_rate, er_rate)
        out["unemployment_employee"], out["unemployment_employer"] = unemp_ee, unemp_er

        # Social tax
        if row["social_tax_rate"] is not None:
            rate = D(row["social_tax_rate"])
            configured, conf_src = rates.value("social", "employer_rate")
            if configured is not None and rate == self.standard_rate("social_tax_rate") and configured != rate:
                self.stop("STOP-RATE-CONFLICT", where, e,
                          f"social tax: {conf_src} = {s(configured)}, matrix {type_source} = {s(rate)}")
            stated = _decimal_or_none(p.get("social_tax_base"), where, "social_tax_base", self.errors)
            minimum, min_src = rates.value("social", "minimum_wage_base")
            base = None
            if stated is not None:
                if stated < gross:
                    self.errors.append(f"{where}: social_tax_base {s(stated)} is below gross {s(gross)}; "
                                       "social tax is due on the whole payment")
                elif money(stated) != stated:
                    self.errors.append(f"{where}: social_tax_base {p.get('social_tax_base')} has more than two decimals")
                else:
                    base = stated
                    source = "social tax base stated by a person"
            elif minimum is None:
                self.stop("STOP-RATE-MISSING", where, e, f"social minimum_wage_base on {on}")
            elif social_gross < minimum:
                self.stop("STOP-SOCIAL-MINIMUM", where, e,
                          f"gross {s(social_gross)} < minimum base {s(minimum)} ({min_src})")
            else:
                base, source = gross, f"gross; person's month {s(social_gross)} ≥ minimum {s(minimum)} ({min_src})"
            if base is not None:
                social = tax.rate_amount(base, rate)
                check_rates["social_tax"] = rate
                self.note(where, "social_tax", social, f"{s(base)} × {pct(rate)} = {social:.2f}",
                          f"rate {type_source}; base {source}")
                out["social_tax_base"], out["social_tax"], out["social_rate"] = base, social, rate

        # Tax-free income used on this payment
        exempt = ZERO
        used_items = []
        if items and not row["tax_free_income"]:
            self.errors.append(f"{where}: payment type {code} ({row['name']}) does not allow tax-free income (KR_MVT_01)")
        available = tax.exemption_room(gross, pension, unemp_ee)
        for n, item in enumerate(items):
            item_code = str(item.get("code") or "").strip()
            if not item_code:
                self.errors.append(f"{where}: tax_free_items[{n}] has no code")
                continue
            if item.get("full_monthly") is True:
                if item_code != BASIC_EXEMPTION_CODE:
                    self.errors.append(f"{where}: full_monthly is only for the basic exemption "
                                       f"({BASIC_EXEMPTION_CODE}); state an amount for code {item_code}")
                    continue
                cap, cap_src = rates.value("income", "metadata.basic_exemption")
                if cap is None:
                    self.stop("STOP-RATE-MISSING", where, e, f"income metadata.basic_exemption on {on}")
                    continue
                if exemption_used is None:
                    continue  # STOP-EXEMPTION-USED asks for it
                amount = tax.full_basic_exemption(cap - exemption_used, available - exempt)
                self.note(where, f"tax_free_{item_code}", amount,
                          f"min({s(cap)}{f' - {s(exemption_used)} used earlier' if exemption_used else ''}, "
                          f"{s(gross)} - {s(pension)} - {s(unemp_ee)}"
                          f"{f' - {s(exempt)}' if exempt else ''}) = {amount:.2f}",
                          f"the person applied for the full monthly exemption; cap {cap_src}")
            else:
                amount = _decimal_or_none(item.get("amount"), where, f"tax_free_items[{n}].amount", self.errors)
                if amount is None:
                    self.stop("STOP-EXEMPTION", where, e, f"code {item_code} has no amount")
                    continue
                if amount < 0 or money(amount) != amount:
                    self.errors.append(f"{where}: tax-free amount {item.get('amount')} must be ≥ 0 with two decimals")
                    continue
                self.note(where, f"tax_free_{item_code}", amount, f"{amount:.2f} as stated",
                          "tax-free income the person applied for")
            exempt += amount
            used_items.append({"code": item_code, "amount": amount})
        if exempt > available:
            self.errors.append(f"{where}: tax-free income {s(exempt)} exceeds gross - pension - unemployment = "
                               f"{s(available)} (KR_MVT_08)")
        out["tax_free_items"], out["exempt"] = used_items, exempt

        # Income tax
        if row["income_tax_rate"] is not None or row["treaty_rate_allowed"]:
            stated_rate = _decimal_or_none(p.get("income_tax_rate"), where, "income_tax_rate", self.errors)
            if row["treaty_rate_allowed"]:
                if stated_rate is None:
                    self.stop("STOP-TREATY-RATE", where, e, f"payment type {code}")
                    return out
                ceiling = D(row["income_tax_rate"]) if row["income_tax_rate"] is not None else Decimal("1")
                if not ZERO <= stated_rate <= ceiling:
                    self.errors.append(f"{where}: treaty income_tax_rate {s(stated_rate)} must be between 0 and "
                                       f"the standard rate {s(ceiling)} for type {code}")
                    return out
                rate, rate_src = stated_rate, "treaty rate stated by a person"
            else:
                if stated_rate is not None:
                    self.errors.append(f"{where}: income_tax_rate is only stated for a payment type that allows a "
                                       f"treaty rate; type {code} uses the matrix rate")
                rate, rate_src = D(row["income_tax_rate"]), f"rate {type_source}"
                configured, conf_src = rates.value("income", "employee_rate")
                if configured is not None and rate == self.standard_rate("income_tax_rate") and configured != rate:
                    self.stop("STOP-RATE-CONFLICT", where, e,
                              f"income tax: {conf_src} = {s(configured)}, matrix {type_source} = {s(rate)}")
            taxable = tax.taxable_income(gross, pension, unemp_ee, exempt)
            income_tax = tax.income_tax(gross, pension, unemp_ee, exempt, rate)
            check_rates["income_tax"] = rate
            self.note(where, "income_tax", income_tax,
                      f"max({s(gross)} - {s(pension)} - {s(unemp_ee)} - {s(exempt)}, 0) × {pct(rate)} "
                      f"= {income_tax:.2f}", rate_src)
            out["income_tax"], out["income_rate"], out["taxable"] = income_tax, rate, taxable
        return out

    def deductions(self, who: str, e: Dict[str, Any], gross: Decimal) -> List[Dict[str, Any]]:
        """Voluntary deductions from employee_deductions. None of them lowers income tax here."""
        result = []
        raw = e.get("deductions") or []
        if not isinstance(raw, list):
            self.errors.append(f"{who}: deductions must be a list")
            return result
        for n, d in enumerate(raw):
            where = f"{who} deduction {d.get('deduction_type') or n + 1}"
            method = d.get("calculation_method")
            if method not in CALCULATION_METHODS:
                self.errors.append(f"{where}: calculation_method must be one of {', '.join(CALCULATION_METHODS)}")
                continue
            if method == "none":
                continue  # a tax handled by this calculation, not a deduction
            if not d.get("deduction_type") or not d.get("deduction_name"):
                self.errors.append(f"{where}: deduction_type and deduction_name are required")
                continue
            if d.get("is_pre_tax") is True:
                self.stop("STOP-DEDUCTION", where, e,
                          "marked pre-tax, but the TSD computes income tax from gross - funded pension - "
                          "unemployment insurance - tax-free income. If it lowers income tax at source, state it "
                          "as tax-free income with its code; otherwise mark it is_pre_tax: false")
                continue
            if d.get("employer_match_percentage") not in (None, "", 0, "0"):
                self.stop("STOP-DEDUCTION", where, e,
                          "has an employer match; this calculation does not book employer contributions to a "
                          "deduction. How should the employer's share be recorded?")
                continue
            if method == "fixed":
                amount = _decimal_or_none(d.get("amount"), where, "amount", self.errors)
                formula = None if amount is None else f"{s(amount)} fixed"
            elif method == "percentage":
                share = _decimal_or_none(d.get("percentage"), where, "percentage", self.errors)
                amount = None if share is None else money(gross * share)
                formula = None if share is None else f"{s(gross)} × {pct(share)} = {amount:.2f}"
            else:  # per_hour
                rate = _decimal_or_none(d.get("per_hour_rate"), where, "per_hour_rate", self.errors)
                hours = _decimal_or_none(d.get("hours"), where, "hours", self.errors)
                if rate is not None and hours is None:
                    self.stop("STOP-DEDUCTION", where, e, "is per hour, but the hours worked are not stated")
                    continue
                amount = None if rate is None else money(rate * hours)
                formula = None if rate is None else f"{s(rate)} × {s(hours)} h = {amount:.2f}"
            if amount is None:
                self.errors.append(f"{where}: the {method} deduction has no amount to calculate from")
                continue
            if amount < 0 or money(amount) != amount:
                self.errors.append(f"{where}: amount {s(amount)} must be ≥ 0 with two decimals")
                continue
            limit = _decimal_or_none(d.get("annual_limit"), where, "annual_limit", self.errors)
            if limit is not None:
                ytd = _decimal_or_none(d.get("deducted_ytd"), where, "deducted_ytd", self.errors)
                if ytd is None:
                    self.stop("STOP-DEDUCTION", where, e,
                              f"has an annual limit of {s(limit)}, but the amount already deducted this year is not stated")
                    continue
                capped = max(min(amount, limit - ytd), ZERO)
                if capped != amount:
                    formula = f"{formula}; capped at annual limit {s(limit)} - {s(ytd)} deducted = {capped:.2f}"
                    amount = capped
            self.note(where, "deduction", amount, formula, f"employee_deduction {d.get('deduction_type')}")
            detail = OrderedDict([("deduction_type", d["deduction_type"]), ("deduction_name", d["deduction_name"]),
                                  ("amount", amount), ("is_pre_tax", False)])
            for key in ("master_vendor_id", "payable_account_number", "expense_account_number"):
                if d.get(key) not in (None, ""):
                    detail[key] = d[key]
            result.append(detail)
        return result

    def check_basic_exemption_cap(self, employees: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> None:
        """The general basic exemption is capped per person per month across all payments (KR_KOOND_02)."""
        per_person: Dict[str, Tuple[Decimal, List[Dict[str, Any]], Dict[str, Any]]] = {}
        for e, r in zip(employees, results):
            key = str(e.get("recipient_code") or f"employee {e.get('employee_id')}")
            used = r.get("exemption_used") or ZERO
            for p in r["payments"]:
                for item in p.get("tax_free_items") or []:
                    if item["code"] == BASIC_EXEMPTION_CODE:
                        total, ps, emp = per_person.get(key, (used, [], e))
                        per_person[key] = (total + item["amount"], ps + [p], emp)
        for person, (total, ps, e) in per_person.items():
            on = _date(ps[0]["source"].get("payment_date")) or _date(self.facts.get("pay_date"))
            if on is None:
                continue
            cap, src = self.rates_on(on).value("income", "metadata.basic_exemption")
            if cap is None:
                self.stop("STOP-RATE-MISSING", f"employee {e.get('employee_id')}", e,
                          f"income metadata.basic_exemption on {on}")
            elif tax.exemption_total_over_cap([total], cap) is not None:
                self.errors.append(f"{person}: basic exemption {s(total)} (with any used earlier this month) "
                                   f"exceeds the monthly maximum "
                                   f"{s(cap)} ({src}) (KR_KOOND_02)")

    # -- output --
    def assemble(self, employees: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> Dict[str, Any]:
        payload_employees, summary_rows = [], []
        tsd_payments: List[Dict[str, Any]] = []
        tsd = self.facts.get("tsd")
        tsd_errors: List[str] = []
        totals = {k: ZERO for k in ("gross", "employee_taxes", "deductions", "net_pay", "employer_taxes",
                                    "employer_cost")}
        for e, r in zip(employees, results):
            live = [p for p in r["payments"] if not p.get("cancel")]
            gross = sum((p["gross"] for p in live), ZERO)
            sums = {k: sum((p.get(k, ZERO) for p in live), ZERO) for k in (
                "income_tax", "pension", "unemployment_employee", "social_tax", "unemployment_employer")}
            employee_taxes = sums["income_tax"] + sums["pension"] + sums["unemployment_employee"]
            employer_taxes = sums["social_tax"] + sums["unemployment_employer"]
            deductions = sum((d["amount"] for d in r["deductions"]), ZERO)
            net = gross - employee_taxes - deductions
            if net < 0:
                raise CalculationError([f"employee {e.get('employee_id')}: taxes and deductions "
                                        f"({s(employee_taxes + deductions)}) exceed gross {s(gross)}; "
                                        "net pay would be negative"])
            self.note(f"employee {e.get('employee_id')}", "net_pay", net,
                      f"{s(gross)} - {s(employee_taxes)} - {s(deductions)} = {net:.2f}",
                      "gross - employee taxes - deductions")

            for p in r["payments"]:
                p["line_id"] = self.line_id(e, p["source"], len(r["payments"]))
            payload_employees.append(self.payload_employee(e, r, live, gross, sums, employee_taxes,
                                                           employer_taxes, deductions, net))
            row = OrderedDict([("employee_id", e.get("employee_id")), ("name", e.get("name")),
                               ("gross", m(gross)), ("employee_taxes", m(employee_taxes)),
                               ("deductions", m(deductions)), ("net_pay", m(net)),
                               ("employer_taxes", m(employer_taxes)), ("employer_cost", m(gross + employer_taxes))])
            summary_rows.append(row)
            for key, value in (("gross", gross), ("employee_taxes", employee_taxes), ("deductions", deductions),
                               ("net_pay", net), ("employer_taxes", employer_taxes),
                               ("employer_cost", gross + employer_taxes)):
                totals[key] += value
            if tsd is not None:
                tsd_payments.extend(self.tsd_payments(e, r, tsd_errors))

        payload: Dict[str, Any] = OrderedDict()
        if self.run_id is not None:
            payload["payroll_run_id"] = self.run_id
        payload["employees"] = payload_employees

        result: Dict[str, Any] = OrderedDict([
            ("status", "calculated"),
            ("calculator", CALCULATOR),
            ("submit_calculation", payload),
            ("summary", OrderedDict([("employees", summary_rows),
                                     ("totals", OrderedDict((k, m(v)) for k, v in totals.items()))])),
        ])
        result["tsd_input"] = None
        if tsd is not None:
            tsd_input = self.tsd_input(tsd, tsd_payments, tsd_errors)
            if tsd_errors:
                raise CalculationError(tsd_errors)
            result["tsd_input"] = tsd_input
            sums = apa.totals(tsd_input)
            result["tsd_totals"] = OrderedDict((code, apa.fmt(v)) for code, v in sums.items())
        result["trace"] = self.trace
        return result

    def payload_employee(self, e, r, live, gross, sums, employee_taxes, employer_taxes, deductions, net):
        lines = []

        def line(line_type: str, category: str, amount: Decimal, description: str, keep_zero: bool = False) -> None:
            if amount > 0 or keep_zero:
                lines.append(OrderedDict([("line_type", line_type), ("category", category), ("amount", m(amount)),
                                          ("side", "CR" if category == "employee_deduction" else "BOTH"),
                                          ("description", description[:200])]))

        def rates_text(key: str) -> str:
            found = sorted({p[key] for p in live if p.get(key) is not None})
            return "/".join(pct(x) for x in found)

        unemp_rates = [p["unemployment_rates"] for p in live if p.get("unemployment_rates")]
        # Income tax is listed even at 0 (tax-free income covers it) when the payment type carries it:
        # submit_calculation needs at least one tax line, and a zero line posts nothing.
        line("income_tax", "employee_deduction", sums["income_tax"], f"Income tax {rates_text('income_rate')}".strip(),
             keep_zero=any(p.get("income_tax") is not None for p in live))
        if sums["unemployment_employee"]:
            line("unemployment_employee", "employee_deduction", sums["unemployment_employee"],
                 f"Unemployment insurance (employee) {pct(unemp_rates[0][0])}")
        if sums["pension"]:
            line("pension", "employee_deduction", sums["pension"],
                 f"Funded pension II pillar {pct(r['pension_rate'])}")
        line("social_tax", "employer_tax", sums["social_tax"], f"Social tax {rates_text('social_rate')}".strip())
        if sums["unemployment_employer"]:
            line("unemployment_employer", "employer_tax", sums["unemployment_employer"],
                 f"Unemployment insurance (employer) {pct(unemp_rates[0][1])}")
        if not lines:
            raise CalculationError([f"employee {e.get('employee_id')}: no tax applies to these payments; "
                                    "submit_calculation needs at least one tax line"])

        regular = e.get("regular_pay")
        out = OrderedDict([
            ("employee_id", e.get("employee_id")),
            ("gross_pay", m(gross)),
            ("regular_pay", m(D(regular)) if regular not in (None, "") else m(gross)),
            ("total_employee_taxes", m(employee_taxes)),
            ("total_employer_taxes", m(employer_taxes)),
            ("total_deductions", m(deductions)),
            ("net_pay", m(net)),
        ])
        if e.get("ytd_gross") not in (None, ""):
            out["ytd_gross"] = m(D(e["ytd_gross"]))
        out["tax_lines"] = lines
        if r["deductions"]:
            out["deduction_details"] = [OrderedDict((k, m(v) if k == "amount" else v) for k, v in d.items())
                                        for d in r["deductions"]]
        out["unemployment_tax_employee"] = m(sums["unemployment_employee"])
        out["pension_contribution"] = m(sums["pension"])
        out["employer_social_tax"] = m(sums["social_tax"])
        out["employer_unemployment"] = m(sums["unemployment_employer"])
        out["metadata"] = OrderedDict([
            ("country", HOME_COUNTRY),
            ("calculator", CALCULATOR),
            ("residency", r["residency"]),
            ("pension_rate", None if r["pension_rate"] is None else s(r["pension_rate"])),
            ("unemployment_applies", r["unemployment_applies"]),
            ("income_tax", m(sums["income_tax"])),
            ("payments", [self.payment_metadata(p) for p in live]),
        ])
        return out

    def payment_metadata(self, p: Dict[str, Any]) -> Dict[str, Any]:
        src = p["source"]
        meta = OrderedDict([("line_id", p.get("line_id")), ("payment_type_code", src.get("payment_type_code")),
                            ("gross", m(p["gross"]))])
        if p.get("social_tax_base") is not None:
            meta["social_tax_base"] = m(p["social_tax_base"])
        if p.get("taxable") is not None:
            meta["taxable_income"] = m(p["taxable"])
        meta["tax_free_items"] = [{"code": i["code"], "amount": m(i["amount"])} for i in p.get("tax_free_items") or []]
        return meta

    def tsd_payments(self, e: Dict[str, Any], r: Dict[str, Any], errors: List[str]) -> List[Dict[str, Any]]:
        out = []
        payments = r["payments"]
        for i, p in enumerate(payments):
            src = p["source"]
            line_id = p.get("line_id")
            if not line_id:
                errors.append(f"{p['where']}: line_id is required for the TSD when there is no payroll_run_id "
                              "or the person has more than one payment")
                continue
            action = str(src.get("action") or "R").upper()
            t: Dict[str, Any] = OrderedDict([("line_id", line_id), ("action", action)])
            if src.get("section"):
                t["section"] = src["section"]
            if action == "T":
                out.append(t)
                continue
            for key in ("payment_date", "calculation_date"):
                if not src.get(key):
                    errors.append(f"{p['where']}: {key} is required for the TSD")
            if not e.get("recipient_code"):
                errors.append(f"employee {e.get('employee_id')}: recipient_code (personal code or MRR code) "
                              "is required for the TSD")
            t["payment_type_code"] = str(src.get("payment_type_code"))
            t["payment_date"] = src.get("payment_date")
            t["calculation_date"] = src.get("calculation_date")
            t["recipient_code"] = e.get("recipient_code")
            for key in ("recipient_code_type", "recipient_country"):
                if e.get(key):
                    t[key] = e[key]
            t["residency"] = r["residency"]
            if e.get("tax_residency_country"):
                t["tax_residency_country"] = e["tax_residency_country"]
            for key in ("a1_country", "work_country"):
                if src.get(key):
                    t[key] = src[key]
            t["gross"] = float(p["gross"])
            if p.get("social_tax") is not None:
                t["social_tax_base"] = float(p["social_tax_base"])
                t["social_tax"] = float(p["social_tax"])
            for key in ("pension", "unemployment_employee", "unemployment_employer"):
                if p.get(key):
                    t[key] = float(p[key])
            if p.get("income_tax") is not None:
                t["income_tax"] = float(p["income_tax"])
            t["tax_free_items"] = [{"code": i["code"], "amount": float(i["amount"])}
                                   for i in p.get("tax_free_items") or []]
            # The rates these figures were worked out with: the generator checks with them,
            # not with defaults of its own (not written to the file).
            if p.get("check_rates"):
                t["check_rates"] = OrderedDict((k, s(v)) for k, v in sorted(p["check_rates"].items()))
            # Not written to the file; /generate-tsd Step 6c names the person EMTA questioned with them.
            if e.get("name"):
                t["recipient_name"] = e["name"]
            if self.run_id is not None:
                t["payroll_run_id"] = self.run_id
            t["employee_id"] = e.get("employee_id")
            out.append(t)
        return out

    def tsd_exemption_cap(self, payments: List[Dict[str, Any]]) -> Optional[Decimal]:
        """The basic-exemption cap in force for the file's month, for the generator's KR_KOOND_02 check.

        Read on the first payment's date. If the configured cap changed in the
        middle of the month, the generator checks with the row in force on that
        date (this script's own check uses each person's first payment date).
        """
        for t in payments:
            on = _date(t.get("payment_date"))
            if on is not None:
                return self.rates_on(on).value("income", "metadata.basic_exemption")[0]
        return None

    def tsd_input(self, tsd: Dict[str, Any], payments: List[Dict[str, Any]], errors: List[str]) -> Dict[str, Any]:
        if not isinstance(tsd, dict) or not tsd.get("regcode"):
            errors.append("tsd.regcode is required to build the TSD input")
            return {}
        data: Dict[str, Any] = OrderedDict()
        for key in ("regcode", "creator", "source_application", "created_at", "file_id", "taxation_period"):
            if tsd.get(key) not in (None, ""):
                data[key] = tsd[key]
        data["payments"] = payments
        cap = self.tsd_exemption_cap(payments)
        if cap is not None:
            data["basic_exemption_monthly_max"] = s(cap)
        if not errors:
            # The generator's own checks: the figures the books carry must be the ones the TSD accepts.
            errors.extend(f"TSD check: {x}" for x in apa.validate(data))
        return data


def calculate(facts: Dict[str, Any], types: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Calculate everything; raises StopPoint (questions) or CalculationError (bad input)."""
    return Calculator(facts, types).run()


def _write(path: Optional[str], data: Any) -> None:
    if path:
        Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Calculate Estonian payroll taxes, net pay and the TSD figures")
    parser.add_argument("--input", required=True, help="facts JSON (input_schema_payroll.json)")
    parser.add_argument("--output", required=True, help="result JSON: status, payload, summary, TSD input, trace")
    parser.add_argument("--payload-output", help="also write the submit_calculation data here")
    parser.add_argument("--tsd-output", help="also write the generate_tsd_apa.py input here (needs 'tsd' in the facts)")
    args = parser.parse_args(argv)
    with open(args.input, encoding="utf-8") as f:
        facts = json.load(f)
    try:
        result = calculate(facts)
    except StopPoint as stop:
        _write(args.output, {"status": "stop", "calculator": CALCULATOR, "questions": stop.stops})
        print("STOP: a person must answer before anything is calculated:", file=sys.stderr)
        for q in stop.stops:
            detail = f" ({q['detail']})" if q.get("detail") else ""
            print(f"  - {q['where']} [{q['code']}] {q['question']}{detail}", file=sys.stderr)
        return EXIT_STOP
    except CalculationError as error:
        _write(args.output, {"status": "error", "calculator": CALCULATOR, "errors": error.errors})
        print("ERRORS (nothing calculated):", file=sys.stderr)
        for message in error.errors:
            print(f"  - {message}", file=sys.stderr)
        return EXIT_ERROR
    _write(args.output, result)
    _write(args.payload_output, result["submit_calculation"])
    if args.tsd_output:
        if result.get("tsd_input") is None:
            print("--tsd-output given, but the facts have no 'tsd' block; no TSD input written", file=sys.stderr)
            return EXIT_ERROR
        _write(args.tsd_output, result["tsd_input"])
    totals = result["summary"]["totals"]
    print(f"Calculated {len(result['summary']['employees'])} employee(s): gross {totals['gross']}, "
          f"employee taxes {totals['employee_taxes']}, deductions {totals['deductions']}, "
          f"net {totals['net_pay']}, employer taxes {totals['employer_taxes']}")
    if result.get("tsd_totals"):
        print("TSD totals: " + ", ".join(f"{k} {v}" for k, v in result["tsd_totals"].items()))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
