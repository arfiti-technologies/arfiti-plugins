#!/usr/bin/env python3
"""Tests for calculate_payroll.py — Estonian payroll taxes calculated by a script.

Every person here is synthetic; no real personal code appears. Expected figures
are worked by hand in the comment next to each case.

Run (from the plugin root):
    python3 -m unittest scripts/test_calculate_payroll.py
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import calculate_payroll as calc  # noqa: E402
import generate_tsd_apa as apa  # noqa: E402

ACCEPTED_SYNTHETIC = HERE / "fixtures" / "apa_tsd_accepted_2026-11_synthetic.xml"

#: The organisation's payroll_tax_jurisdiction rows, shaped as query() returns them
#: (values as seeded by the EE onboarding template).
JURISDICTIONS = [
    {"id": 11, "country_code": "EE", "tax_type": "income", "tax_name": "Estonian Income Tax",
     "employee_rate": "0.220000", "effective_from": "2025-01-01", "effective_to": None, "is_active": True,
     "metadata": {"basic_exemption": 700}},
    {"id": 12, "country_code": "EE", "tax_type": "social", "tax_name": "Estonian Social Tax",
     "employer_rate": "0.330000", "minimum_wage_base": "886.00", "effective_from": "2025-01-01",
     "effective_to": None, "is_active": True, "metadata": {}},
    {"id": 13, "country_code": "EE", "tax_type": "unemployment", "tax_name": "Unemployment Insurance",
     "employee_rate": "0.016000", "employer_rate": "0.008000", "effective_from": "2025-01-01",
     "effective_to": None, "is_active": True, "metadata": {}},
    {"id": 14, "country_code": "EE", "tax_type": "pension_ii_pillar", "tax_name": "Pension II Pillar",
     "employee_rate": "0.020000", "effective_from": "2025-01-01", "effective_to": None, "is_active": True,
     "metadata": {"voluntary": True}},
]

# Facts in the shape of the TSD e-MTA accepted on 2 November 2026; people, codes and pay are invented.
# No tax figure is supplied: the script must reach the fixture's figures itself.
ACCEPTED_FACTS = {
    "payroll_run_id": 9,
    "pay_date": "2026-11-02",
    "payroll_tax_jurisdictions": JURISDICTIONS,
    "tsd": {"regcode": "17266831", "creator": "Test Accountant", "source_application": "Arfiti ERP",
            "created_at": "2026-11-02T12:00:00"},
    "employees": [
        {"employee_id": 65, "name": "Synthetic Board Member", "recipient_code": "30001010010",
         "residency": "resident", "pension_rate": "2%",
         "tax_free_income": [{"code": "610", "amount": 700.00}],
         "payments": [{"payment_type_code": "21", "gross": 2750.55,
                       "payment_date": "2026-11-02", "calculation_date": "2026-10-31"}]},
        {"employee_id": 134, "name": "Synthetic Employee", "recipient_code": "40001010020",
         "residency": "resident", "pension_rate": "2%", "unemployment_applies": True,
         "tax_free_income": [{"code": "610", "amount": 700.00}],
         "payments": [{"payment_type_code": "10", "gross": 1200.00,
                       "payment_date": "2026-11-02", "calculation_date": "2026-10-31"}]},
    ],
}


def facts_with(*employees, **top):
    """Facts for the given employees, with the standard rates and run."""
    data = {"payroll_run_id": 42, "pay_date": "2026-12-05",
            "payroll_tax_jurisdictions": copy.deepcopy(JURISDICTIONS),
            "employees": [copy.deepcopy(e) for e in employees]}
    data.update(top)
    return data


def synthetic_code(employee_id):
    """An Estonian-shaped personal code with a WRONG check digit, so it can belong to no one."""
    first10 = f"490010{employee_id:04d}"
    w1, w2 = (1, 2, 3, 4, 5, 6, 7, 8, 9, 1), (3, 4, 5, 6, 7, 8, 9, 1, 2, 3)
    r = sum(int(c) * w for c, w in zip(first10, w1)) % 11
    if r == 10:
        r = sum(int(c) * w for c, w in zip(first10, w2)) % 11 % 10
    return first10 + str((r + 1) % 10)


def salary(gross, employee_id=1, **person):
    """One resident salary payment (type 10) with every person fact stated."""
    e = {"employee_id": employee_id, "recipient_code": synthetic_code(employee_id), "residency": "resident",
         "pension_rate": "2%", "unemployment_applies": True,
         "tax_free_income": [{"code": "610", "amount": 700.00}],
         "payments": [{"payment_type_code": "10", "gross": gross,
                       "payment_date": "2026-12-05", "calculation_date": "2026-11-30"}]}
    e.update(person)
    return e


def lines(employee):
    return {line["line_type"]: line["amount"] for line in employee["tax_lines"]}


def stops_of(facts):
    with self_raises(calc.StopPoint) as ctx:
        calc.calculate(facts)
    return sorted(s["code"] for s in ctx.exception.stops)


class self_raises:
    """assertRaises outside a TestCase, returning the exception."""

    def __init__(self, kind):
        self.kind, self.exception = kind, None

    def __enter__(self):
        return self

    def __exit__(self, kind, value, tb):
        if kind is None:
            raise AssertionError(f"{self.kind.__name__} not raised")
        if not issubclass(kind, self.kind):
            return False
        self.exception = value
        return True


class AcceptedFileTest(unittest.TestCase):
    def test_reproduces_the_tsd_fixture_byte_for_byte(self):
        result = calc.calculate(ACCEPTED_FACTS)
        self.assertEqual(apa.validate(result["tsd_input"]), [])
        self.assertEqual(apa.generate_tsd_apa(result["tsd_input"]),
                         ACCEPTED_SYNTHETIC.read_text(encoding="utf-8"))
        self.assertEqual(result["tsd_totals"]["TOTAL"], "1951.01")

    def test_books_carry_the_same_figures_as_the_declaration(self):
        result = calc.calculate(ACCEPTED_FACTS)
        board, employee = result["submit_calculation"]["employees"]
        # Board fee 2750.55: pension 55.01; income (2750.55-55.01-700)×22% = 439.02; social 907.68.
        self.assertEqual(lines(board), {"income_tax": "439.02", "pension": "55.01", "social_tax": "907.68"})
        self.assertEqual((board["total_employee_taxes"], board["net_pay"]), ("494.03", "2256.52"))
        # Salary 1200: pension 24, unemployment 19.20/9.60, income (1200-24-19.20-700)×22% = 100.50, social 396.
        self.assertEqual(lines(employee), {"income_tax": "100.50", "pension": "24.00", "unemployment_employee": "19.20",
                                           "social_tax": "396.00", "unemployment_employer": "9.60"})
        self.assertEqual(employee["net_pay"], "1056.30")
        self.assertEqual(result["submit_calculation"]["payroll_run_id"], 9)
        tsd = {p["line_id"]: p for p in result["tsd_input"]["payments"]}
        self.assertEqual(set(tsd), {"Payroll-9-E65", "Payroll-9-E134"})
        self.assertEqual(tsd["Payroll-9-E134"]["income_tax"], 100.5)

    def test_same_facts_in_another_order_give_the_same_figures(self):
        shuffled = dict(ACCEPTED_FACTS, employees=list(reversed(ACCEPTED_FACTS["employees"])))
        a = {e["employee_id"]: e for e in calc.calculate(ACCEPTED_FACTS)["submit_calculation"]["employees"]}
        b = {e["employee_id"]: e for e in calc.calculate(shuffled)["submit_calculation"]["employees"]}
        self.assertEqual(a, b)

    def test_every_figure_has_a_trace_entry(self):
        trace = calc.calculate(ACCEPTED_FACTS)["trace"]
        figures = {(t["where"], t["figure"]) for t in trace}
        self.assertIn(("employee 134 payment 1", "income_tax"), figures)
        self.assertIn(("employee 134 payment 1", "unemployment_employer"), figures)
        self.assertIn(("employee 65", "net_pay"), figures)
        income = next(t for t in trace if t["figure"] == "income_tax" and "134" in t["where"])
        self.assertEqual(income["formula"], "max(1200 - 24 - 19.2 - 700, 0) × 22% = 100.50")
        unemployment = next(t for t in trace if t["figure"] == "unemployment_employee")
        self.assertIn("payroll_tax_jurisdiction unemployment (id 13).employee_rate", unemployment["source"])


class RuleTest(unittest.TestCase):
    """Hand-worked cases, one per rule."""

    def employee(self, *employees, **top):
        return calc.calculate(facts_with(*employees, **top))["submit_calculation"]["employees"]

    def test_salary_with_basic_exemption(self):
        # 3500: unemployment 56.00, pension 70.00, income (3500-56-70-700)×22% = 588.28,
        # net 3500-714.28 = 2785.72, social 1155.00, employer unemployment 28.00.
        (e,) = self.employee(salary(3500))
        self.assertEqual(lines(e), {"income_tax": "588.28", "unemployment_employee": "56.00", "pension": "70.00",
                                    "social_tax": "1155.00", "unemployment_employer": "28.00"})
        self.assertEqual((e["total_employee_taxes"], e["net_pay"], e["total_employer_taxes"]),
                         ("714.28", "2785.72", "1183.00"))

    def test_no_tax_free_income(self):
        # 900, no exemption: income (900-18-14.40)×22% = 190.872 → 190.87.
        (e,) = self.employee(salary(900, tax_free_income=[]))
        self.assertEqual(lines(e)["income_tax"], "190.87")

    def test_person_not_in_the_funded_pension(self):
        # rate 0: no pension line; income (900-14.40-700)×22% = 40.832 → 40.83.
        (e,) = self.employee(salary(900, pension_rate=0))
        self.assertNotIn("pension", lines(e))
        self.assertEqual(lines(e)["income_tax"], "40.83")

    def test_six_percent_pension(self):
        # 2000: pension 120, unemployment 32, income (2000-120-32-700)×22% = 252.56.
        (e,) = self.employee(salary(2000, pension_rate="6%"))
        self.assertEqual((lines(e)["pension"], lines(e)["income_tax"]), ("120.00", "252.56"))
        self.assertEqual(e["metadata"]["pension_rate"], "0.06")

    def test_unemployment_insurance_does_not_apply(self):
        # 1500, unemployment off: pension 30, income (1500-30-700)×22% = 169.40; no unemployment lines.
        (e,) = self.employee(salary(1500, unemployment_applies=False))
        self.assertEqual(lines(e), {"income_tax": "169.40", "pension": "30.00", "social_tax": "495.00"})

    def test_board_fee_carries_no_unemployment_and_needs_no_answer_about_it(self):
        board = salary(2000)
        del board["unemployment_applies"]
        board["payments"][0]["payment_type_code"] = "21"
        (e,) = self.employee(board)
        self.assertNotIn("unemployment_employee", lines(e))
        # income (2000-40-700)×22% = 277.20
        self.assertEqual(lines(e)["income_tax"], "277.20")

    def test_full_monthly_exemption_is_capped_by_the_configured_maximum(self):
        # 3500 applying the full monthly exemption → 700 (income.metadata.basic_exemption).
        (e,) = self.employee(salary(3500, tax_free_income=[{"code": "610", "full_monthly": True}],
                                       basic_exemption_used_this_month=0))
        self.assertEqual(lines(e)["income_tax"], "588.28")
        self.assertEqual(e["metadata"]["payments"][0]["tax_free_items"], [{"code": "610", "amount": "700.00"}])

    def test_full_monthly_exemption_never_exceeds_the_income_left(self):
        # Board fee 600, base stated 886: pension 12; exemption min(700, 600-12) = 588; income 0
        # (an income tax line of 0.00 is still listed); social 886×33% = 292.38.
        board = salary(600, tax_free_income=[{"code": "610", "full_monthly": True}],
                       basic_exemption_used_this_month=0)
        board["payments"][0].update(payment_type_code="21", social_tax_base=886)
        (e,) = self.employee(board)
        self.assertEqual(lines(e), {"income_tax": "0.00", "pension": "12.00", "social_tax": "292.38"})
        self.assertEqual(e["metadata"]["payments"][0]["tax_free_items"], [{"code": "610", "amount": "588.00"}])
        self.assertEqual(e["net_pay"], "588.00")

    def test_stated_social_tax_base_at_the_minimum(self):
        # 500 with base 886 stated by a person: social 292.38; income (500-10-8-400)×22% = 18.04.
        e = salary(500, tax_free_income=[{"code": "610", "amount": 400}])
        e["payments"][0]["social_tax_base"] = 886
        (out,) = self.employee(e)
        self.assertEqual((lines(out)["social_tax"], lines(out)["income_tax"]), ("292.38", "18.04"))

    def test_two_payments_together_above_the_minimum_need_no_answer(self):
        # Two salaries of 500 to one person: 1000 ≥ 886, so each pays 33% of its own gross.
        e = salary(500, tax_free_income=[])
        second = dict(e["payments"][0], line_id="Payroll-42-E1-b")
        e["payments"][0]["line_id"] = "Payroll-42-E1-a"
        e["payments"].append(second)
        (out,) = self.employee(e)
        # per payment: social 165, pension 10, unemployment 8/4, income (500-10-8)×22% = 106.04
        self.assertEqual(lines(out), {"income_tax": "212.08", "unemployment_employee": "16.00", "pension": "20.00",
                                      "social_tax": "330.00", "unemployment_employer": "8.00"})
        self.assertEqual(out["gross_pay"], "1000.00")

    def test_exemption_stated_on_each_payment(self):
        e = salary(1000, tax_free_income=None)
        del e["tax_free_income"]
        first = e["payments"][0]
        first.update(line_id="A", tax_free_items=[{"code": "610", "amount": 300}])
        e["payments"].append(dict(first, line_id="B", tax_free_items=[{"code": "610", "amount": 400}]))
        (out,) = self.employee(e)
        # each: pension 20, unemployment 16; income (1000-36-300)×22% = 146.08 and (1000-36-400)×22% = 124.08
        self.assertEqual(lines(out)["income_tax"], "270.16")

    def test_treaty_rate_stated_by_a_person(self):
        # Non-resident service fee (type 123), treaty rate 10% stated: unemployment 32/16,
        # no funded pension on this type, income (2000-32)×10% = 196.80, social 660.
        e = salary(2000, residency="non_resident", tax_free_income=[], tax_residency_country="FI")
        del e["pension_rate"]
        e["payments"][0].update(payment_type_code="123", income_tax_rate=0.10)
        result = calc.calculate(facts_with(e, tsd={"regcode": "12345678", "creator": "T"}))
        (out,) = result["submit_calculation"]["employees"]
        self.assertEqual(lines(out), {"income_tax": "196.80", "unemployment_employee": "32.00",
                                      "social_tax": "660.00", "unemployment_employer": "16.00"})
        self.assertEqual(lines(out) and out["tax_lines"][0]["description"], "Income tax 10%")
        self.assertEqual(result["tsd_input"]["payments"][0]["tax_residency_country"], "FI")

    def test_voluntary_deductions_reduce_net_pay_not_income_tax(self):
        # 3500 as in test_salary_with_basic_exemption (taxes 714.28), then court order 500 fixed
        # and union fee 1% of gross = 35.00: net 3500-714.28-535 = 2250.72.
        e = salary(3500, deductions=[
            {"deduction_type": "court_enforcement", "deduction_name": "Court order (synthetic)",
             "calculation_method": "fixed", "amount": 500, "is_pre_tax": False, "payable_account_number": "2710"},
            {"deduction_type": "union_fee", "deduction_name": "Union fee", "calculation_method": "percentage",
             "percentage": 0.01, "is_pre_tax": False},
        ])
        (out,) = self.employee(e)
        self.assertEqual(lines(out)["income_tax"], "588.28")
        self.assertEqual((out["total_deductions"], out["net_pay"]), ("535.00", "2250.72"))
        self.assertEqual([d["amount"] for d in out["deduction_details"]], ["500.00", "35.00"])
        self.assertEqual(out["deduction_details"][0]["payable_account_number"], "2710")

    def test_deduction_capped_at_its_annual_limit(self):
        # Fixed 200 with an annual limit of 1000 and 900 already deducted → 100.
        e = salary(3500, deductions=[{"deduction_type": "loan", "deduction_name": "Loan repayment",
                                      "calculation_method": "fixed", "amount": 200, "annual_limit": 1000,
                                      "deducted_ytd": 900, "is_pre_tax": False}])
        (out,) = self.employee(e)
        self.assertEqual(out["total_deductions"], "100.00")

    def test_per_hour_deduction(self):
        e = salary(3500, deductions=[{"deduction_type": "canteen", "deduction_name": "Canteen",
                                      "calculation_method": "per_hour", "per_hour_rate": 0.25, "hours": 168,
                                      "is_pre_tax": False}])
        (out,) = self.employee(e)
        self.assertEqual(out["total_deductions"], "42.00")

    def test_rates_come_from_the_jurisdiction_rows(self):
        facts = facts_with(salary(1000))
        facts["payroll_tax_jurisdictions"][2]["employee_rate"] = "0.020"  # a changed unemployment rate
        (out,) = calc.calculate(facts)["submit_calculation"]["employees"]
        self.assertEqual(lines(out)["unemployment_employee"], "20.00")

    def test_the_latest_row_in_force_applies(self):
        facts = facts_with(salary(1000))
        later = dict(facts["payroll_tax_jurisdictions"][2], id=99, employee_rate="0.020", effective_from="2026-06-01")
        facts["payroll_tax_jurisdictions"].append(later)
        (out,) = calc.calculate(facts)["submit_calculation"]["employees"]
        self.assertEqual(lines(out)["unemployment_employee"], "20.00")
        facts["pay_date"] = "2026-05-05"
        for p in facts["employees"][0]["payments"]:
            p["payment_date"] = "2026-05-05"
        (out,) = calc.calculate(facts)["submit_calculation"]["employees"]
        self.assertEqual(lines(out)["unemployment_employee"], "16.00")

    def test_a_later_row_supersedes_two_rows_from_the_same_date_in_any_order(self):
        base = facts_with(salary(1000))["payroll_tax_jurisdictions"][2]
        a = dict(base, id=97)
        b = dict(base, id=98)
        c = dict(base, id=99, employee_rate="0.020", effective_from="2026-06-01")
        for order in ([a, b, c], [c, a, b], [a, c, b]):
            facts = facts_with(salary(1000))
            rows = facts["payroll_tax_jurisdictions"]
            rows[2:3] = [dict(r) for r in order]
            (out,) = calc.calculate(facts)["submit_calculation"]["employees"]
            self.assertEqual(lines(out)["unemployment_employee"], "20.00", [r["id"] for r in order])

    def test_full_monthly_exemption_after_some_was_used_earlier_this_month(self):
        # 300 of the 700 used on an advance run: 3500 → 400 left; taxable 3500-70-56-400 = 2974,
        # income tax 654.28.
        (e,) = self.employee(salary(3500, tax_free_income=[{"code": "610", "full_monthly": True}],
                                    basic_exemption_used_this_month=300))
        self.assertEqual(lines(e)["income_tax"], "654.28")

    def test_full_monthly_exemption_when_the_month_is_already_used_up(self):
        # 800 recorded as used earlier (over the 700 cap): nothing is left, so no exemption here,
        # and the KR_KOOND_02 check reports the earlier excess.
        with self_raises(calc.CalculationError) as ctx:
            calc.calculate(facts_with(salary(3500, tax_free_income=[{"code": "610", "full_monthly": True}],
                                             basic_exemption_used_this_month=800)))
        self.assertIn("KR_KOOND_02", "\n".join(ctx.exception.errors))
        # 700 used earlier: exactly nothing left; taxable 3500-70-56 = 3374, income tax 742.28.
        (e,) = self.employee(salary(3500, tax_free_income=[{"code": "610", "full_monthly": True}],
                                    basic_exemption_used_this_month=700))
        self.assertEqual(lines(e)["income_tax"], "742.28")

    def test_a_type_with_its_own_rate_is_not_compared_with_the_row(self):
        # Type 48 carries 10% income tax in the matrix; the 22% row describes the standard rate,
        # so there is nothing to ask. 1000 with no exemption → 100.00.
        e = salary(1000, tax_free_income=[])
        e["payments"][0]["payment_type_code"] = "48"
        (out,) = self.employee(e)
        self.assertEqual(lines(out)["income_tax"], "100.00")

    def test_a_cancellation_line_carries_only_its_id_to_the_tsd(self):
        e = salary(1000)
        e["payments"][0]["line_id"] = "Payroll-42-E1"
        e["payments"].append({"line_id": "Payroll-41-E1", "action": "T"})
        result = calc.calculate(facts_with(e, tsd={"regcode": "12345678", "creator": "T"}))
        self.assertEqual(result["tsd_input"]["payments"][1], {"line_id": "Payroll-41-E1", "action": "T"})
        (out,) = result["submit_calculation"]["employees"]
        self.assertEqual(out["gross_pay"], "1000.00")

    def test_the_documented_input_example_calculates(self):
        facts = json.loads((HERE / "input_schema_payroll.json").read_text(encoding="utf-8"))
        result = calc.calculate(facts)
        self.assertEqual(result["status"], "calculated")

    def test_payload_satisfies_the_server_identities(self):
        e = salary(2345.67, deductions=[{"deduction_type": "x", "deduction_name": "X", "calculation_method": "fixed",
                                         "amount": 12.34, "is_pre_tax": False}])
        (out,) = self.employee(e)
        D = Decimal
        employee_lines = sum(D(t["amount"]) for t in out["tax_lines"] if t["category"] == "employee_deduction")
        employer_lines = sum(D(t["amount"]) for t in out["tax_lines"] if t["category"] == "employer_tax")
        self.assertEqual(employee_lines, D(out["total_employee_taxes"]))
        self.assertEqual(employer_lines, D(out["total_employer_taxes"]))
        self.assertEqual(D(out["gross_pay"]) - D(out["total_employee_taxes"]) - D(out["total_deductions"]),
                         D(out["net_pay"]))
        for t in out["tax_lines"]:
            self.assertEqual(t["side"], "CR" if t["category"] == "employee_deduction" else "BOTH")


class SharedCalculationTest(unittest.TestCase):
    """The books and the declaration are worked out by one module, so they cannot drift apart."""

    def test_the_payroll_script_and_the_tsd_check_share_one_module(self):
        self.assertIs(calc.tax, apa.tax)

    def test_a_changed_configured_rate_reaches_the_tsd_check(self):
        # Unemployment insurance changed to 2% / 1% in the configuration: 1000 → 20.00 / 10.00.
        # The TSD check used to recompute with 1.6% / 0.8% of its own and refuse the file.
        facts = facts_with(salary(1000), tsd={"regcode": "12345678", "creator": "T"})
        facts["payroll_tax_jurisdictions"][2].update(employee_rate="0.020", employer_rate="0.010")
        result = calc.calculate(facts)
        (payment,) = result["tsd_input"]["payments"]
        self.assertEqual((payment["unemployment_employee"], payment["unemployment_employer"]), (20.0, 10.0))
        self.assertEqual(payment["check_rates"], {"income_tax": "0.22", "social_tax": "0.33",
                                                  "unemployment_employee": "0.02",
                                                  "unemployment_employer": "0.01"})
        self.assertEqual(apa.validate(result["tsd_input"]), [])

    def test_a_changed_basic_exemption_cap_reaches_the_tsd_check(self):
        # Cap raised to 750 in the configuration; full monthly exemption on 2000 uses 750.
        facts = facts_with(salary(2000, tax_free_income=[{"code": "610", "full_monthly": True}],
                                  basic_exemption_used_this_month=0),
                           tsd={"regcode": "12345678", "creator": "T"})
        facts["payroll_tax_jurisdictions"][0]["metadata"] = {"basic_exemption": 750}
        result = calc.calculate(facts)
        self.assertEqual(result["tsd_input"]["basic_exemption_monthly_max"], "750")
        self.assertEqual(result["tsd_input"]["payments"][0]["tax_free_items"], [{"code": "610", "amount": 750.0}])
        self.assertEqual(apa.validate(result["tsd_input"]), [])

    def test_the_treaty_rate_used_is_checked_by_the_generator(self):
        e = salary(2000, residency="non_resident", tax_free_income=[], tax_residency_country="FI")
        del e["pension_rate"]
        e["payments"][0].update(payment_type_code="123", income_tax_rate=0.10)
        data = calc.calculate(facts_with(e, tsd={"regcode": "12345678", "creator": "T"}))["tsd_input"]
        self.assertEqual(data["payments"][0]["check_rates"]["income_tax"], "0.1")
        self.assertEqual(apa.validate(data), [])
        data["payments"][0]["income_tax"] = 200.00  # not (2000 − 32) × 10% = 196.80
        self.assertIn("KR_TM_4", "\n".join(apa.validate(data)))


class RoundingTest(unittest.TestCase):
    def test_amounts_rounding_at_the_half_cent(self):
        # 1234.56: social 407.4048 → 407.40, pension 24.6912 → 24.69, unemployment 19.75296 → 19.75 and
        # 9.87648 → 9.88, income (1234.56-24.69-19.75-700)×22% = 107.8264 → 107.83.
        (e,) = calc.calculate(facts_with(salary(1234.56)))["submit_calculation"]["employees"]
        self.assertEqual(lines(e), {"social_tax": "407.40", "pension": "24.69", "unemployment_employee": "19.75",
                                    "unemployment_employer": "9.88", "income_tax": "107.83"})

    def test_an_exact_half_cent_rounds_up(self):
        # 1000.50 × 33% = 330.165 exactly → 330.17 (half up; banker's rounding would give 330.16).
        (e,) = calc.calculate(facts_with(salary(1000.50)))["submit_calculation"]["employees"]
        self.assertEqual(lines(e)["social_tax"], "330.17")
        # Income tax on a taxable 100.75: 100.75 × 22% = 22.165 → 22.17.
        low = salary(100.75, pension_rate=0, unemployment_applies=False, tax_free_income=[])
        low["payments"][0]["social_tax_base"] = 886
        (e,) = calc.calculate(facts_with(low))["submit_calculation"]["employees"]
        self.assertEqual(lines(e)["income_tax"], "22.17")

    def test_each_payment_is_rounded_before_the_person_total(self):
        # Two payments of 0.25 × 2% → 0.005 each → 0.01 each (0.02), not 0.50 × 2% = 0.01.
        e = salary(0.25, tax_free_income=[], unemployment_applies=False)
        e["payments"][0].update(line_id="a", social_tax_base=443)
        e["payments"].append(dict(e["payments"][0], line_id="b"))
        (out,) = calc.calculate(facts_with(e))["submit_calculation"]["employees"]
        self.assertEqual(lines(out)["pension"], "0.02")


class StopTest(unittest.TestCase):
    """The script stops with a question wherever the records do not answer, and never fills one in."""

    def stops(self, mutate, base=None):
        facts = facts_with(base or salary(900))
        mutate(facts["employees"][0])
        return stops_of(facts)

    def test_residency_not_recorded(self):
        self.assertEqual(self.stops(lambda e: e.pop("residency")), ["STOP-RESIDENCY"])

    def test_funded_pension_rate_not_recorded(self):
        self.assertEqual(self.stops(lambda e: e.pop("pension_rate")), ["STOP-PENSION-RATE"])
        self.assertEqual(self.stops(lambda e: e.update(pension_rate=None)), ["STOP-PENSION-RATE"])

    def test_unemployment_insurance_unclear(self):
        self.assertEqual(self.stops(lambda e: e.pop("unemployment_applies")), ["STOP-UNEMPLOYMENT"])
        self.assertEqual(self.stops(lambda e: e.update(unemployment_applies="yes")), ["STOP-UNEMPLOYMENT"])

    def test_tax_free_income_not_stated(self):
        self.assertEqual(self.stops(lambda e: e.pop("tax_free_income")), ["STOP-EXEMPTION"])

    def test_tax_free_amount_missing(self):
        self.assertEqual(self.stops(lambda e: e.update(tax_free_income=[{"code": "650"}])), ["STOP-EXEMPTION"])

    def test_tax_free_income_split_across_payments(self):
        def two(e):
            first = e["payments"][0]
            first["line_id"] = "a"
            e["payments"].append(dict(first, line_id="b"))
        self.assertEqual(self.stops(two), ["STOP-EXEMPTION-SPLIT"])

    def test_pay_below_the_social_tax_minimum_base(self):
        def low(e):
            e["payments"][0]["gross"] = 500
            e["tax_free_income"] = []
        self.assertEqual(self.stops(low), ["STOP-SOCIAL-MINIMUM"])

    def test_treaty_rate(self):
        def treaty(e):
            e.update(residency="non_resident", tax_free_income=[])
            e["payments"][0]["payment_type_code"] = "123"
        self.assertEqual(self.stops(treaty), ["STOP-TREATY-RATE"])

    def test_unknown_payment_type(self):
        self.assertEqual(self.stops(lambda e: e["payments"][0].update(payment_type_code="999")),
                         ["STOP-UNKNOWN-TYPE"])
        self.assertEqual(self.stops(lambda e: e["payments"][0].update(payment_type_code="")), ["STOP-UNKNOWN-TYPE"])

    def test_rate_not_configured(self):
        facts = facts_with(salary(900))
        facts["payroll_tax_jurisdictions"] = [r for r in JURISDICTIONS if r["tax_type"] != "unemployment"]
        self.assertEqual(stops_of(facts), ["STOP-RATE-MISSING"])

    def test_configured_rate_differs_from_the_matrix(self):
        facts = facts_with(salary(900))
        facts["payroll_tax_jurisdictions"][0] = dict(JURISDICTIONS[0], employee_rate="0.20")
        self.assertEqual(stops_of(facts), ["STOP-RATE-CONFLICT"])

    def test_pre_tax_deduction(self):
        def pre_tax(e):
            e["deductions"] = [{"deduction_type": "pension_iii", "deduction_name": "III pillar",
                                "calculation_method": "fixed", "amount": 100, "is_pre_tax": True}]
        self.assertEqual(self.stops(pre_tax), ["STOP-DEDUCTION"])

    def test_deduction_limit_without_the_year_to_date(self):
        def limited(e):
            e["deductions"] = [{"deduction_type": "loan", "deduction_name": "Loan", "calculation_method": "fixed",
                                "amount": 100, "annual_limit": 500, "is_pre_tax": False}]
        self.assertEqual(self.stops(limited), ["STOP-DEDUCTION"])

    def test_full_monthly_exemption_without_what_was_used_earlier(self):
        self.assertEqual(self.stops(lambda e: e.update(tax_free_income=[{"code": "610", "full_monthly": True}])),
                         ["STOP-EXEMPTION-USED"])

    def test_social_minimum_base_not_configured(self):
        facts = facts_with(salary(900))
        facts["payroll_tax_jurisdictions"][1] = dict(JURISDICTIONS[1], minimum_wage_base=None)
        self.assertEqual(stops_of(facts), ["STOP-RATE-MISSING"])

    def test_basic_exemption_cap_not_configured(self):
        facts = facts_with(salary(900))
        facts["payroll_tax_jurisdictions"][0] = dict(JURISDICTIONS[0], metadata={})
        self.assertEqual(stops_of(facts), ["STOP-RATE-MISSING"])

    def test_configured_social_tax_rate_differs_from_the_matrix(self):
        facts = facts_with(salary(900))
        facts["payroll_tax_jurisdictions"][1] = dict(JURISDICTIONS[1], employer_rate="0.30")
        self.assertEqual(stops_of(facts), ["STOP-RATE-CONFLICT"])

    def test_deduction_with_an_employer_match(self):
        def match(e):
            e["deductions"] = [{"deduction_type": "savings", "deduction_name": "Savings", "calculation_method":
                                "fixed", "amount": 50, "is_pre_tax": False, "employer_match_percentage": 0.5}]
        self.assertEqual(self.stops(match), ["STOP-DEDUCTION"])

    def test_per_hour_deduction_without_hours(self):
        def no_hours(e):
            e["deductions"] = [{"deduction_type": "canteen", "deduction_name": "Canteen", "calculation_method":
                                "per_hour", "per_hour_rate": 0.25, "is_pre_tax": False}]
        self.assertEqual(self.stops(no_hours), ["STOP-DEDUCTION"])

    def test_a1_variant_the_matrix_does_not_have(self):
        def a1(e):
            e["payments"][0].update(payment_type_code="13", a1_country="EE", work_country="FI")
        self.assertEqual(self.stops(a1), ["STOP-UNKNOWN-TYPE"])

    def test_every_open_question_is_reported_at_once(self):
        def strip(e):
            e.pop("pension_rate")
            e.pop("tax_free_income")
            e.pop("residency")
        self.assertEqual(self.stops(strip), ["STOP-EXEMPTION", "STOP-PENSION-RATE", "STOP-RESIDENCY"])

    def test_stop_carries_the_question_and_who(self):
        facts = facts_with(salary(900, name="Synthetic Person"))
        del facts["employees"][0]["pension_rate"]
        with self_raises(calc.StopPoint) as ctx:
            calc.calculate(facts)
        (stop,) = ctx.exception.stops
        self.assertEqual((stop["employee_id"], stop["name"]), (1, "Synthetic Person"))
        self.assertIn("never assumed", stop["question"])


class ErrorTest(unittest.TestCase):
    def errors(self, facts):
        with self_raises(calc.CalculationError) as ctx:
            calc.calculate(facts)
        return "\n".join(ctx.exception.errors)

    def test_basic_exemption_above_the_monthly_maximum(self):
        e = salary(1000, tax_free_income=None)
        del e["tax_free_income"]
        e["payments"][0].update(line_id="a", tax_free_items=[{"code": "610", "amount": 400}])
        e["payments"].append(dict(e["payments"][0], line_id="b"))
        self.assertIn("KR_KOOND_02", self.errors(facts_with(e)))

    def test_tax_free_income_above_the_income_left(self):
        self.assertIn("KR_MVT_08", self.errors(facts_with(salary(600, tax_free_income=[{"code": "610", "amount": 600}],
                                                                 payments=[{"payment_type_code": "21", "gross": 600,
                                                                            "social_tax_base": 886,
                                                                            "payment_date": "2026-12-05"}]))))

    def test_residency_must_fit_the_payment_type(self):
        self.assertIn("KR_VM_03", self.errors(facts_with(salary(900, residency="non_resident"))))

    def test_pension_rate_outside_the_choices(self):
        self.assertIn("is not one of 0, 2%, 4%, 6%", self.errors(facts_with(salary(900, pension_rate="3%"))))

    def test_net_pay_cannot_go_negative(self):
        e = salary(900, deductions=[{"deduction_type": "x", "deduction_name": "X", "calculation_method": "fixed",
                                     "amount": 5000, "is_pre_tax": False}])
        self.assertIn("net pay would be negative", self.errors(facts_with(e)))

    def test_exemption_stated_twice(self):
        e = salary(900)
        e["payments"][0]["tax_free_items"] = []
        self.assertIn("not both", self.errors(facts_with(e)))

    def test_jurisdiction_rows_are_required(self):
        facts = facts_with(salary(900))
        del facts["payroll_tax_jurisdictions"]
        self.assertIn("payroll_tax_jurisdictions is required", self.errors(facts))

    def test_two_rows_in_force_from_the_same_date_are_refused_in_any_order(self):
        base = JURISDICTIONS[2]
        old = dict(base, id=96, effective_from="2024-01-01")
        for order in ([base, dict(base, id=98), old], [old, base, dict(base, id=98)]):
            facts = facts_with(salary(1000))
            facts["payroll_tax_jurisdictions"][2:3] = [dict(r) for r in order]
            self.assertIn("tax_type 'unemployment' take effect on the same date", self.errors(facts))

    def test_payroll_run_id_is_required(self):
        facts = facts_with(salary(1000))
        del facts["payroll_run_id"]
        self.assertIn("payroll_run_id is required", self.errors(facts))

    def test_treaty_rate_above_the_standard_rate(self):
        e = salary(2000, residency="non_resident", tax_free_income=[], tax_residency_country="FI")
        del e["pension_rate"]
        e["payments"][0].update(payment_type_code="123", income_tax_rate=0.5)
        self.assertIn("between 0 and the standard rate 0.22", self.errors(facts_with(e)))

    def test_exemption_used_earlier_counts_toward_the_monthly_maximum(self):
        # 700 stated on this payment plus 100 used earlier this month = 800 > 700.
        e = salary(1000, basic_exemption_used_this_month=100)
        self.assertIn("KR_KOOND_02", self.errors(facts_with(e)))

    def test_tsd_needs_dates_and_codes(self):
        e = salary(900)
        del e["recipient_code"]
        self.assertIn("recipient_code", self.errors(facts_with(e, tsd={"regcode": "12345678"})))


class CommandLineTest(unittest.TestCase):
    def run_script(self, facts, *extra):
        with tempfile.TemporaryDirectory(prefix="payroll calc ") as tmp:
            tmp = Path(tmp)
            (tmp / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
            args = [sys.executable, str(HERE / "calculate_payroll.py"), "--input", str(tmp / "facts.json"),
                    "--output", str(tmp / "out.json"), "--payload-output", str(tmp / "payload.json"), *extra]
            done = subprocess.run(args, capture_output=True, text=True, check=False)
            files = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in tmp.glob("*.json")
                     if p.name != "facts.json"}
        return done, files

    def test_calculated(self):
        done, files = self.run_script(ACCEPTED_FACTS, "--tsd-output", "/dev/null")
        self.assertEqual(done.returncode, calc.EXIT_OK, done.stderr)
        self.assertEqual(files["out.json"]["status"], "calculated")
        self.assertEqual(files["payload.json"], files["out.json"]["submit_calculation"])
        self.assertIn("TOTAL 1951.01", done.stdout)

    def test_stop_writes_the_questions_and_no_payload(self):
        facts = copy.deepcopy(ACCEPTED_FACTS)
        del facts["employees"][1]["pension_rate"]
        done, files = self.run_script(facts)
        self.assertEqual(done.returncode, calc.EXIT_STOP)
        self.assertEqual(files["out.json"]["status"], "stop")
        self.assertNotIn("payload.json", files)
        self.assertIn("STOP-PENSION-RATE", done.stderr)

    def test_error_exit_code(self):
        facts = copy.deepcopy(ACCEPTED_FACTS)
        facts["employees"][1]["pension_rate"] = "5%"
        done, files = self.run_script(facts)
        self.assertEqual(done.returncode, calc.EXIT_ERROR)
        self.assertEqual(files["out.json"]["status"], "error")


if __name__ == "__main__":
    unittest.main()
