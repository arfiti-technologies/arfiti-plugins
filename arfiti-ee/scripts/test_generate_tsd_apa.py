#!/usr/bin/env python3
"""Tests for generate_tsd_apa.py (data-based TSD, XBRL GL).

The main fixture has the structure of the XBRL GL file e-MTA accepted for 17266831
on 02.11.2026; its personal codes, creator and every amount except the basic
exemption are invented. The
generator must reproduce it byte for byte from JSON input. When the original
file is available (TSD_APA_ACCEPTED, default ~/Downloads/APA_TSD_17266831_2026-11.xml),
both files are compared with every personal code, creator name and pay amount masked,
so the structure cannot drift from what e-MTA accepted without real personal data
ever appearing in the repository.

Run (from the plugin root):
    python3 -m unittest scripts/test_generate_tsd_apa.py
"""

from __future__ import annotations

import copy
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_tsd  # noqa: E402
import generate_tsd_apa as apa  # noqa: E402
import validate_tsd_apa  # noqa: E402

FIXTURES = HERE / "fixtures"
ACCEPTED_SYNTHETIC = FIXTURES / "apa_tsd_accepted_2026-11_synthetic.xml"
EMTA_CANCELLATION = FIXTURES / "emta_example_cancellation_20251017.xml"
ACCEPTED_ORIGINAL = Path(os.environ.get(
    "TSD_APA_ACCEPTED", str(Path.home() / "Downloads" / "APA_TSD_17266831_2026-11.xml")
))
PERSONAL_DATA = re.compile(
    r"(<gl-cor:identifierCode contextRef=\"now\">|<gl-bus:creator contextRef=\"now\">)[^<]*"
)
# Only a well-formed amount is masked; the 700.00 basic exemption stays compared.
PAY_AMOUNT = re.compile(
    r"(<gl-(?:cor:amount|cor:taxAmount|bus:measurableQuantity) [^>]*>)(?!700\.00<)\d+\.\d{2}(?=<)"
)
GL = "{http://www.xbrl.org/int/gl/cor/2015-03-25}"

# Invented amounts. October 2026 pay, paid 02.11.2026 → November taxation period.
ACCEPTED_INPUT = {
    "regcode": "17266831",
    "creator": "Test Accountant",
    "source_application": "Arfiti ERP",
    "created_at": "2026-11-02T12:00:00",
    "payments": [
        {
            "line_id": "Payroll-9-E65",
            "action": "R",
            "payment_type_code": "21",
            "payment_date": "2026-11-02",
            "calculation_date": "2026-10-31",
            "recipient_code": "30001010010",
            "residency": "resident",
            "gross": 2750.55,
            "social_tax_base": 2750.55,
            "social_tax": 907.68,
            "pension": 55.01,
            "income_tax": 439.02,
            "tax_free_items": [{"code": "610", "amount": 700.00}],
        },
        {
            "line_id": "Payroll-9-E134",
            "action": "R",
            "payment_type_code": "10",
            "payment_date": "2026-11-02",
            "calculation_date": "2026-10-31",
            "recipient_code": "40001010020",
            "residency": "resident",
            "gross": 1200.00,
            "social_tax_base": 1200.00,
            "social_tax": 396.00,
            "pension": 24.00,
            "unemployment_employee": 19.20,
            "unemployment_employer": 9.60,
            "income_tax": 100.50,
            "tax_free_items": [{"code": "610", "amount": 700.00}],
        },
    ],
}


def _input(**changes):
    data = copy.deepcopy(ACCEPTED_INPUT)
    data.update(changes)
    return data


def _errors_with(mutate) -> str:
    data = copy.deepcopy(ACCEPTED_INPUT)
    mutate(data)
    return "\n".join(apa.validate(data))


def _masked(text: str) -> str:
    return PAY_AMOUNT.sub(r"\1***", PERSONAL_DATA.sub(r"\1***", text))


def _shape(elem):
    """Tag/text tree of an element, ignoring indentation."""
    return (elem.tag, (elem.text or "").strip(), [_shape(child) for child in elem])


class AcceptedFileTest(unittest.TestCase):
    def test_reproduces_the_fixture_byte_for_byte(self):
        self.assertEqual(apa.validate(ACCEPTED_INPUT), [])
        self.assertEqual(
            apa.generate_tsd_apa(ACCEPTED_INPUT),
            ACCEPTED_SYNTHETIC.read_text(encoding="utf-8"),
        )

    @unittest.skipUnless(ACCEPTED_ORIGINAL.exists(), "original accepted file not available")
    def test_fixture_matches_the_original_accepted_file(self):
        self.assertEqual(
            _masked(ACCEPTED_ORIGINAL.read_text(encoding="utf-8")),
            _masked(ACCEPTED_SYNTHETIC.read_text(encoding="utf-8")),
        )

    def test_totals_add_up_the_payments(self):
        sums = apa.totals(ACCEPTED_INPUT)
        self.assertEqual(apa.fmt(sums["TSD_KTM"]), "539.52")
        self.assertEqual(apa.fmt(sums["TSD_SM"]), "1303.68")
        self.assertEqual(apa.fmt(sums["TSD_KP"]), "79.01")
        self.assertEqual(apa.fmt(sums["TSD_TK"] + sums["TSD_TTK"]), "28.80")
        self.assertEqual(apa.fmt(sums["TOTAL"]), "1951.01")

    def test_write_names_file_by_taxation_month(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = apa.write_tsd_apa(ACCEPTED_INPUT, Path(tmp))
            self.assertEqual(path.name, "APA_TSD_17266831_2026-11.xml")
            ET.parse(path)  # well-formed


class TaxationPeriodTest(unittest.TestCase):
    def test_period_is_the_payment_month_not_the_salary_month(self):
        self.assertEqual(apa.taxation_period(ACCEPTED_INPUT), (2026, 11))
        xml = apa.generate_tsd_apa(ACCEPTED_INPUT)
        self.assertIn('<gl-cor:periodCoveredStart contextRef="now">2026-11-01<', xml)
        self.assertIn('<gl-cor:periodCoveredEnd contextRef="now">2026-11-30<', xml)

    def test_payments_in_two_months_are_refused(self):
        errors = _errors_with(lambda d: d["payments"][1].update(payment_date="2026-10-30"))
        self.assertIn("KR_VALIDATE_XBRL_FILE_7", errors)

    def test_explicit_period_must_contain_every_payment(self):
        self.assertIn("KR_XBRL_VALJAMAKSED_17", "\n".join(apa.validate(_input(taxation_period="2026-10"))))

    def test_calculation_after_payment_is_refused(self):
        errors = _errors_with(lambda d: d["payments"][0].update(calculation_date="2026-11-03"))
        self.assertIn("KR_YLD_25", errors)


class RecordRulesTest(unittest.TestCase):
    def test_duplicate_line_id_is_refused(self):
        errors = _errors_with(lambda d: d["payments"][1].update(line_id="Payroll-9-E65"))
        self.assertIn("KR_XBRL_VALJAMAKSED_2", errors)

    def test_same_line_id_in_another_section_is_allowed(self):
        def mutate(d):
            d["payments"][1].update(line_id="Payroll-9-E65", section="EE0201002")
        self.assertEqual(_errors_with(mutate), "")

    def test_unknown_action_is_refused(self):
        self.assertIn("KR_XBRL_VALJAMAKSED_3", _errors_with(lambda d: d["payments"][0].update(action="X")))

    def test_missing_type_recipient_and_dates_are_refused(self):
        def mutate(d):
            for key in ("payment_type_code", "recipient_code", "payment_date", "calculation_date"):
                d["payments"][0].pop(key)
        errors = _errors_with(mutate)
        for rule in ("KR_XBRL_VALJAMAKSED_7", "KR_XBRL_VALJAMAKSED_12", "KR_YLD_11", "KR_XBRL_VALJAMAKSED_16"):
            self.assertIn(rule, errors)


class ArithmeticTest(unittest.TestCase):
    def test_income_tax_subtracts_the_unemployment_premium(self):
        # 100.50 = (1200 − 24 − 19.20 − 700) × 22%; the old check expected 104.72.
        self.assertEqual(_errors_with(lambda d: None), "")
        self.assertIn("KR_TM_4", _errors_with(lambda d: d["payments"][1].update(income_tax=104.72)))

    def test_wrong_social_tax_is_refused(self):
        self.assertIn("KR_SM_04", _errors_with(lambda d: d["payments"][0].update(social_tax=1000.00)))

    def test_wrong_unemployment_premiums_are_refused(self):
        def mutate(d):
            d["payments"][1].update(unemployment_employee=10.00, unemployment_employer=9.00)
        errors = _errors_with(mutate)
        self.assertIn("KR_TK_3", errors)
        self.assertIn("KR_TTK_2", errors)

    def test_exemption_above_taxable_income_is_refused(self):
        def mutate(d):
            d["payments"][1].update(gross=600.00, social_tax_base=600.00, social_tax=198.00,
                                    pension=12.00, unemployment_employee=9.60,
                                    unemployment_employer=4.80, income_tax=0)
        self.assertIn("KR_MVT_08", _errors_with(mutate))

    def test_basic_exemption_over_monthly_max_per_person_is_refused(self):
        # Two runs paid to the same person in one month: the 700 applies once.
        def mutate(d):
            second = copy.deepcopy(d["payments"][0])
            second["line_id"] = "Payroll-10-E65"
            d["payments"].append(second)
        self.assertIn("KR_KOOND_02", _errors_with(mutate))

    def test_stated_rates_replace_the_defaults(self):
        # Unemployment at 2% / 1% stated by the calculation: 1200 → 24.00 / 12.00, income
        # (1200 − 24 − 24 − 700) × 22% = 99.44. Without the stated rates the defaults refuse it.
        def mutate(d, stated):
            d["payments"][1].update(unemployment_employee=24.00, unemployment_employer=12.00, income_tax=99.44)
            if stated:
                d["payments"][1]["check_rates"] = {"unemployment_employee": "0.02",
                                                   "unemployment_employer": "0.01"}
        self.assertEqual(_errors_with(lambda d: mutate(d, True)), "")
        errors = _errors_with(lambda d: mutate(d, False))
        self.assertIn("KR_TK_3", errors)
        self.assertIn("KR_TTK_2", errors)

    def test_stated_basic_exemption_cap_replaces_the_default(self):
        def mutate(d):
            d["payments"][0]["tax_free_items"] = [{"code": "610", "amount": 750.00}]
            d["payments"][0]["income_tax"] = 428.02  # (2750.55 − 55.01 − 750) × 22%
            d["payments"][1]["tax_free_items"] = []
            d["payments"][1]["income_tax"] = 254.50  # (1200 − 24 − 19.20) × 22%
        self.assertIn("KR_KOOND_02", _errors_with(mutate))
        self.assertEqual(_errors_with(lambda d: (mutate(d), d.update(basic_exemption_monthly_max="750"))), "")

    def test_an_unknown_check_rate_is_refused(self):
        errors = _errors_with(lambda d: d["payments"][0].update(check_rates={"pension": "0.02"}))
        self.assertIn("check_rates.pension", errors)

    def test_a_stated_rate_cannot_replace_the_matrix_rate(self):
        # Type 21 carries 33% social tax and 22% income tax in the matrix: a stated 20% / 0%
        # is refused, never used to accept a lower amount.
        def social(d):
            d["payments"][0].update(social_tax=550.11, check_rates={"social_tax": "0.20"})
        errors = _errors_with(social)
        self.assertIn("check_rates.social_tax 0.2 differs from the matrix rate 0.33", errors)
        self.assertIn("KR_SM_04", errors)
        errors = _errors_with(lambda d: d["payments"][0].update(income_tax=0, check_rates={"income_tax": "0"}))
        self.assertIn("differs from the matrix rate 0.22", errors)
        self.assertIn("KR_TM_4", errors)
        self.assertEqual(_errors_with(lambda d: d["payments"][0].update(
            check_rates={"social_tax": "0.33", "income_tax": "0.22"})), "")

    def test_malformed_check_rates_are_errors_not_crashes(self):
        for value in ({"social_tax": "abc"}, {"unemployment_employee": "-0.5"}, {"unemployment_employer": "2"},
                      ["0.33"], "0.33"):
            with self.subTest(value=value):
                self.assertTrue(_errors_with(lambda d: d["payments"][1].update(check_rates=value)))

    def test_basic_exemption_cap_must_be_positive(self):
        for value in ("-1", "0", "abc"):
            with self.subTest(value=value):
                self.assertIn("must be a positive amount",
                              _errors_with(lambda d: d.update(basic_exemption_monthly_max=value)))

    def test_the_tolerance_is_two_cents(self):
        # Social tax of payment 1 is 396.00 exactly: 396.02 passes, 396.03 is refused.
        self.assertEqual(_errors_with(lambda d: d["payments"][1].update(social_tax=396.02)), "")
        self.assertIn("KR_SM_04", _errors_with(lambda d: d["payments"][1].update(social_tax=396.03)))

    def test_negative_amounts_are_refused(self):
        self.assertIn("gross must be > 0", _errors_with(lambda d: d["payments"][0].update(gross=-10)))


class CorrectionsTest(unittest.TestCase):
    def test_cancellation_matches_emta_example_structure(self):
        data = {
            "regcode": "10235688",
            "taxation_period": "2026-09",
            "created_at": "2026-10-02T09:36:51",
            "payments": [{"line_id": "Tehing_2111", "action": "T"}],
        }
        self.assertEqual(apa.validate(data), [])
        ours = ET.fromstring(apa.generate_tsd_apa(data)).find(f".//{GL}entryHeader")
        theirs = ET.parse(EMTA_CANCELLATION).getroot().find(f".//{GL}entryHeader")
        self.assertEqual(_shape(ours), _shape(theirs))

    def test_modify_resends_the_whole_payment(self):
        data = _input()
        data["payments"][0]["action"] = "M"
        xml = apa.generate_tsd_apa(data)
        self.assertIn(">M</gl-cor:accountSubID>", xml)
        self.assertIn(">2750.55</gl-cor:amount>", xml)

    def test_cancelled_payments_do_not_count_in_totals(self):
        data = _input()
        data["payments"][1] = {"line_id": "Payroll-9-E134", "action": "T"}
        self.assertEqual(apa.validate(data), [])
        self.assertEqual(apa.fmt(apa.totals(data)["TSD_TK"]), "0.00")


# EMTA's example APA_TSD_lahteandmed_ariuhingule_naide_XML_20251017.xml, record
# Tehing_21114 (resident, Estonian A1, work in Finland) and record Tehing_21116
# (non-resident with an MRR code, tax resident in Latvia): their <gl-cor:account>
# blocks, which carry no personal data.
EMTA_A1_ACCOUNT = """<gl-cor:account xmlns:gl-cor="http://www.xbrl.org/int/gl/cor/2015-03-25">
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">10</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">VALJAMLIIK2023ap</gl-cor:accountSubType></gl-cor:accountSub>
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">R</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">TOIMINGUTYYP2023ap</gl-cor:accountSubType></gl-cor:accountSub>
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">EE</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">A1_RIIGID_enum</gl-cor:accountSubType>
    <gl-cor:segmentParentTuple><gl-cor:parentSubaccountCode contextRef="now">RR_A1</gl-cor:parentSubaccountCode><gl-cor:parentSubaccountType contextRef="now">RIIGIROLL2022ap</gl-cor:parentSubaccountType></gl-cor:segmentParentTuple></gl-cor:accountSub>
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">FI</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">RTK2T2013ap</gl-cor:accountSubType>
    <gl-cor:segmentParentTuple><gl-cor:parentSubaccountCode contextRef="now">RR_TOOKOHA_ASUKOHT</gl-cor:parentSubaccountCode><gl-cor:parentSubaccountType contextRef="now">RIIGIROLL2022ap</gl-cor:parentSubaccountType></gl-cor:segmentParentTuple></gl-cor:accountSub>
</gl-cor:account>"""
EMTA_MRR_ACCOUNT = """<gl-cor:account xmlns:gl-cor="http://www.xbrl.org/int/gl/cor/2015-03-25">
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">120</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">VALJAMLIIK2023ap</gl-cor:accountSubType></gl-cor:accountSub>
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">R</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">TOIMINGUTYYP2023ap</gl-cor:accountSubType></gl-cor:accountSub>
  <gl-cor:accountSub><gl-cor:accountSubID contextRef="now">LV</gl-cor:accountSubID><gl-cor:accountSubType contextRef="now">RTK2T2013ap</gl-cor:accountSubType>
    <gl-cor:segmentParentTuple><gl-cor:parentSubaccountCode contextRef="now">RR_MAKSURESIDENTSUSE_RIIK</gl-cor:parentSubaccountCode><gl-cor:parentSubaccountType contextRef="now">RIIGIROLL2022ap</gl-cor:parentSubaccountType></gl-cor:segmentParentTuple></gl-cor:accountSub>
</gl-cor:account>"""

# Synthetic codes; amounts as in EMTA's example records.
A1_PAYMENT = {
    "line_id": "Tehing_21114", "payment_type_code": "10", "payment_date": "2026-09-10",
    "calculation_date": "2026-08-31", "recipient_code": "47911110111", "residency": "resident",
    "a1_country": "EE", "work_country": "FI", "tax_free_items": [],
    "gross": 1000, "social_tax_base": 1000, "social_tax": 330, "pension": 20,
    "unemployment_employee": 16, "unemployment_employer": 8,
}
MRR_PAYMENT = {
    "line_id": "Tehing_21116", "payment_type_code": "120", "payment_date": "2026-09-10",
    "calculation_date": "2026-08-31", "recipient_code": "A0003689779", "recipient_code_type": "MRR_KOOD",
    "residency": "non_resident", "tax_residency_country": "LV",
    "gross": 1000, "social_tax_base": 1000, "social_tax": 330,
    "unemployment_employee": 16, "unemployment_employer": 8, "income_tax": 62.48,
    "tax_free_items": [{"code": "610", "amount": 700}],
}


def _one(payment, regcode="10235688"):
    return {"regcode": regcode, "created_at": "2026-10-02T09:36:51", "payments": [dict(payment)]}


def _detail(xml: str):
    return ET.fromstring(xml).find(f".//{GL}entryDetail")


class NonResidentTest(unittest.TestCase):
    def test_a1_and_work_country_match_emta_example(self):
        data = _one(A1_PAYMENT)
        self.assertEqual(apa.validate(data), [])
        ours = _detail(apa.generate_tsd_apa(data)).find(f"{GL}account")
        self.assertEqual(_shape(ours), _shape(ET.fromstring(EMTA_A1_ACCOUNT)))

    def test_mrr_code_and_tax_residency_match_emta_example(self):
        data = _one(MRR_PAYMENT)
        self.assertEqual(apa.validate(data), [])
        detail = _detail(apa.generate_tsd_apa(data))
        self.assertEqual(_shape(detail.find(f"{GL}account")), _shape(ET.fromstring(EMTA_MRR_ACCOUNT)))
        # An MRR code is written as EMTA issued it, without a country prefix.
        self.assertEqual(detail.find(f"{GL}identifierReference/{GL}identifierCode").text, "A0003689779")
        self.assertEqual(detail.find(f"{GL}identifierReference/{GL}identifierDescription").text, "MRR_KOOD")

    def test_personal_code_of_a_non_resident_keeps_the_ee_prefix(self):
        payment = {**MRR_PAYMENT, "recipient_code": "47911110111", "recipient_code_type": "ISIKUKOOD",
                   "tax_residency_country": "FI"}
        detail = _detail(apa.generate_tsd_apa(_one(payment)))
        self.assertEqual(detail.find(f"{GL}identifierReference/{GL}identifierCode").text, "EE47911110111")

    def test_mrr_code_takes_no_country(self):
        errors = "\n".join(apa.validate(_one({**MRR_PAYMENT, "recipient_country": "LT"})))
        self.assertIn("recipient_country applies only to personal codes", errors)

    def test_non_resident_salary_carries_no_funded_pension(self):
        errors = "\n".join(apa.validate(_one({**MRR_PAYMENT, "pension": 20})))
        self.assertIn("KR_KOP_01", errors)

    def test_estonian_a1_salary_carries_no_income_tax_or_exemption(self):
        payment = {**A1_PAYMENT, "income_tax": 10, "tax_free_items": [{"code": "610", "amount": 700}]}
        errors = "\n".join(apa.validate(_one(payment)))
        self.assertIn("KR_TM_1", errors)
        self.assertIn("KR_MVT_01", errors)

    def test_foreign_a1_salary_carries_no_social_tax_or_premiums(self):
        payment = {**A1_PAYMENT, "a1_country": "FI", "work_country": "EE", "income_tax": 70.40}
        errors = "\n".join(apa.validate(_one(payment)))
        for rule in ("KR_SM_02", "KR_KOP_01", "KR_TK_1"):
            self.assertIn(rule, errors)
        clean = {k: v for k, v in payment.items()
                 if k not in ("social_tax", "social_tax_base", "pension",
                              "unemployment_employee", "unemployment_employer")}
        clean["income_tax"] = 220.00
        self.assertEqual(apa.validate(_one(clean)), [])

    def test_a1_and_work_country_pairing(self):
        cases = (
            ({"work_country": None}, "KR_YLD2_06"),
            ({"a1_country": None}, "KR_YLD2_08"),
            ({"a1_country": "LV"}, "KR_YLD2_07"),
            ({"work_country": "EE"}, "KR_YLD2_09"),
            ({"a1_country": "EST"}, "KR_XBRL_VALJAMAKSED_15"),
        )
        for change, rule in cases:
            with self.subTest(rule=rule):
                self.assertIn(rule, "\n".join(apa.validate(_one({**A1_PAYMENT, **change}))))

    def test_residency_must_fit_the_payment_type(self):
        self.assertIn("KR_VM_04", "\n".join(apa.validate(_one({**MRR_PAYMENT, "tax_residency_country": "EE"}))))
        resident = {**ACCEPTED_INPUT["payments"][1], "tax_residency_country": "FI"}
        self.assertIn("KR_VM_03", "\n".join(apa.validate(_one(resident))))

    def test_a1_variant_the_type_does_not_have_is_refused(self):
        # A non-resident board fee (156) has no Estonian-A1 variant in EMTA's matrix.
        payment = {"line_id": "B1", "payment_type_code": "156", "payment_date": "2026-09-10",
                   "calculation_date": "2026-08-31", "recipient_code": "47911110111",
                   "residency": "non_resident", "tax_free_items": [],
                   "a1_country": "EE", "work_country": "FI", "gross": 500}
        self.assertIn("KR_YLD2_02", "\n".join(apa.validate(_one(payment))))

    def test_rates_come_from_the_matrix(self):
        # 150: artist's fee to a non-resident, income tax 10%.
        payment = {"line_id": "S1", "payment_type_code": "150", "payment_date": "2026-09-10",
                   "calculation_date": "2026-08-31", "recipient_code": "47911110111",
                   "residency": "non_resident", "tax_free_items": [],
                   "tax_residency_country": "FI", "gross": 1000, "social_tax_base": 1000, "social_tax": 330,
                   "unemployment_employee": 16, "unemployment_employer": 8}
        # Treaty rates are allowed for 150, so the generator leaves the income tax to EMTA.
        self.assertEqual(apa.validate(_one({**payment, "income_tax": 98.40})), [])
        # 120 has no treaty rate: 22%, checked.
        salary = {**payment, "payment_type_code": "120", "income_tax": 98.40}
        self.assertIn("× 22% = 216.48 (KR_TM_4)", "\n".join(apa.validate(_one(salary))))


@unittest.skipUnless(validate_tsd_apa.xmllint_available(), "xmllint not installed")
class SchemaTest(unittest.TestCase):
    """Every file the generator writes validates against EMTA's XSDs."""

    def _assert_valid(self, xml: str, name: str = "apa.xml"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text(xml, encoding="utf-8")
            valid, messages = validate_tsd_apa.validate_file(path)
        self.assertTrue(valid, "\n".join(messages))

    def test_accepted_file_and_emta_example_validate(self):
        for path in (ACCEPTED_SYNTHETIC, EMTA_CANCELLATION):
            valid, messages = validate_tsd_apa.validate_file(path)
            self.assertTrue(valid, f"{path.name}: {messages}")

    def test_generated_add_modify_cancel_and_benefits_validate(self):
        data = _input()
        self._assert_valid(apa.generate_tsd_apa(data))
        data["payments"][0]["action"] = "M"
        data["payments"][1]["section"] = "EE0201002"
        self._assert_valid(apa.generate_tsd_apa(data))
        data["payments"].append({"line_id": "Payroll-8-E65", "action": "T"})
        self._assert_valid(apa.generate_tsd_apa(data))

    def test_country_roles_and_mrr_code_validate(self):
        data = _one(A1_PAYMENT)
        data["payments"].append(dict(MRR_PAYMENT))
        self._assert_valid(apa.generate_tsd_apa(data))

    def test_schema_refuses_a_broken_file(self):
        broken = ACCEPTED_SYNTHETIC.read_text(encoding="utf-8").replace(
            "iso4217:eur</gl-muc:defaultCurrency>", "iso4217:usd</gl-muc:defaultCurrency>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.xml"
            path.write_text(broken, encoding="utf-8")
            valid, messages = validate_tsd_apa.validate_file(path)
        self.assertFalse(valid)
        self.assertTrue(any("defaultCurrency" in m for m in messages))

    def test_validates_when_the_plugin_path_has_a_space(self):
        # XML_CATALOG_FILES is space-separated: a plain path with a space split
        # into two catalogs, the offline XBRL schemas were not found and a valid
        # file was reported INVALID. The catalog is passed as a file: URI.
        import importlib.util
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            scripts = Path(tmp) / "plugin folder" / "scripts"
            shutil.copytree(HERE / "schemas", scripts / "schemas")
            shutil.copy(HERE / "validate_tsd_apa.py", scripts / "validate_tsd_apa.py")
            spec = importlib.util.spec_from_file_location("validate_tsd_apa_spaced", scripts / "validate_tsd_apa.py")
            spaced = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(spaced)
            self.assertIn(" ", str(spaced.CATALOG))
            fixture = scripts / "accepted file.xml"
            shutil.copy(ACCEPTED_SYNTHETIC, fixture)
            valid, messages = spaced.validate_file(fixture)
        self.assertTrue(valid, "\n".join(messages[:5]))


class OldGeneratorIncomeTaxCheckTest(unittest.TestCase):
    """generate_tsd.py (pre-10/2026 tsd_vorm): c1110_Kp is pension only."""

    def _data(self, income_tax):
        return {
            "regcode": "17266831", "year": 2026, "month": 9,
            "persons": [{
                "personal_id": "40001010020", "full_name": "TEST EMPLOYEE",
                "payments": [{
                    "payment_type_code": "10", "gross": 1200.00, "social_tax_base": 1200.00,
                    "social_tax": 396.00, "combined_kp": 24.00,
                    "unemployment_employee": 19.20, "unemployment_employer": 9.60,
                    "income_tax": income_tax,
                    "tax_free_items": [{"code": "610", "amount": 700.00}],
                }],
            }],
        }

    def test_correct_salary_row_passes(self):
        self.assertEqual(generate_tsd.validate(self._data(100.50)), [])

    def test_income_tax_ignoring_unemployment_is_refused(self):
        self.assertTrue(generate_tsd.validate(self._data(104.72)))


class MissingTaxDataTest(unittest.TestCase):
    """AR-1625: a missing residency or exemption is an error, never a default."""

    def test_missing_residency_is_refused(self):
        errors = _errors_with(lambda d: d["payments"][0].pop("residency"))
        self.assertIn("residency is required", errors)

    def test_missing_tax_free_items_is_refused(self):
        errors = _errors_with(lambda d: d["payments"][1].pop("tax_free_items"))
        self.assertIn("tax_free_items is required", errors)

    def test_an_explicit_empty_exemption_list_is_accepted(self):
        def no_exemption(d):
            p = d["payments"][1]
            p["tax_free_items"] = []
            p["income_tax"] = 254.50  # (1200 − 24 − 19.20) × 22%
        self.assertEqual(_errors_with(no_exemption), "")

    def test_stated_residency_must_fit_the_payment_type(self):
        errors = "\n".join(apa.validate(_one({**MRR_PAYMENT, "residency": "resident"})))
        self.assertIn("but residency is resident (KR_VM_04)", errors)

    def test_cancellation_needs_no_tax_data(self):
        cancel = {"line_id": "Payroll-9-E65", "action": "T"}
        self.assertEqual(apa.validate(_input(payments=[cancel], taxation_period="2026-11")), [])

    def test_old_generator_refuses_a_missing_exemption_list(self):
        data = OldGeneratorIncomeTaxCheckTest._data(None, 100.50)
        data["persons"][0]["payments"][0].pop("tax_free_items")
        self.assertIn("tax_free_items is required", "\n".join(generate_tsd.validate(data)))


if __name__ == "__main__":
    unittest.main()
