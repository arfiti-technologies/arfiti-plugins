#!/usr/bin/env python3
"""Tests for tsd_apa_corrections.py: reading sent files and EMTA feedback, replaying a month, planning R/M/T.

Personal codes are synthetic. The feedback samples are EMTA's own
(APA_TSD_tagasisideraporti_naidis_warning_red_blue_black_vigadega_20260910.xml
shape), cut to the parts the tool reads.

Run (from the plugin root):
    python3 -m unittest scripts/test_tsd_apa_corrections.py
"""

from __future__ import annotations

import copy
import sys
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_tsd_apa as apa  # noqa: E402
import tsd_apa_corrections as corr  # noqa: E402
from test_generate_tsd_apa import ACCEPTED_INPUT, ACCEPTED_SYNTHETIC, EMTA_CANCELLATION  # noqa: E402

A, B = "Payroll-9-E65", "Payroll-9-E134"


def _feedback(*lines, result="OK"):
    """EMTA feedback with (line_id, code, printed level) messages in section EE0201001."""
    validations = "".join(
        f"<validation><errorLevel>{'WARNING' if level == 'WARNING' else 'ERROR'}</errorLevel>"
        f"<lineReferences><lineReference><lineInternalId>{line}</lineInternalId></lineReference></lineReferences></validation>"
        for line, _code, level in lines)
    details = "".join(
        f"<entryDetail><lineReferences><lineReference><lineInternalId>{line}</lineInternalId></lineReference></lineReferences>"
        f"<data><code>{code}</code><description>{level}</description><info>{code} text</info></data></entryDetail>"
        for line, code, level in lines)
    return (f'<processing result="{result}"><entryHeader><entryNumber>EE0201001</entryNumber>'
            f"<validations>{validations}</validations><responseData>{details}</responseData></entryHeader></processing>")


def _input(**changes):
    data = copy.deepcopy(ACCEPTED_INPUT)
    data.update(changes)
    return data


def _sent(data):
    return apa.generate_tsd_apa(data)


class ReadSentTest(unittest.TestCase):
    def test_reads_back_what_the_generator_wrote(self):
        payments = corr.read_sent(ACCEPTED_SYNTHETIC.read_text(encoding="utf-8"))
        self.assertEqual([p["line_id"] for p in payments], [A, B])
        first = payments[0]
        self.assertEqual((first["action"], first["payment_type_code"], first["recipient_code"]), ("R", "21", "30001010010"))
        self.assertEqual((first["payment_date"], first["calculation_date"]), ("2026-11-02", "2026-10-31"))
        self.assertEqual(first["tax_free_items"], [{"code": "610", "amount": "700.00"}])
        self.assertEqual(corr._norm(first), corr._norm(ACCEPTED_INPUT["payments"][0]))
        self.assertEqual(corr._norm(payments[1]), corr._norm(ACCEPTED_INPUT["payments"][1]))

    def test_reads_back_country_roles_and_an_mrr_code(self):
        from test_generate_tsd_apa import A1_PAYMENT, MRR_PAYMENT
        data = _input(regcode="10235688", payments=[dict(A1_PAYMENT), dict(MRR_PAYMENT)])
        a1, mrr = corr.read_sent(_sent(data))
        self.assertEqual((a1["a1_country"], a1["work_country"], a1["recipient_country"]), ("EE", "FI", "EE"))
        self.assertEqual((mrr["recipient_code"], mrr["recipient_code_type"]), ("A0003689779", "MRR_KOOD"))
        self.assertNotIn("recipient_country", mrr)
        self.assertEqual(mrr["tax_residency_country"], "LV")
        for sent, given in ((a1, A1_PAYMENT), (mrr, MRR_PAYMENT)):
            self.assertEqual(corr._norm(sent), corr._norm(given))
        # A changed country is a change EMTA must be told about.
        state = corr.emta_state([(_sent(data), _feedback())])
        moved = _input(regcode="10235688", payments=[{**A1_PAYMENT, "work_country": "LV"}, dict(MRR_PAYMENT)])
        result = corr.plan(moved, state)
        self.assertEqual([(p["line_id"], p["action"]) for p in result["corrections"]["payments"]],
                         [("Tehing_21114", "M")])

    def test_reads_emta_cancellation_example(self):
        payments = corr.read_sent(EMTA_CANCELLATION.read_text(encoding="utf-8"))
        self.assertTrue(payments and all(p["action"] == "T" for p in payments))


class FeedbackTest(unittest.TestCase):
    def test_colour_comes_from_the_rule_code(self):
        # The old report format prints only ERROR; the rule table knows KR_TM_4 is red.
        fb = corr.read_feedback(_feedback((A, "KR_TM_4", "ERROR"), (B, "KR_XBRL_VALJAMAKSED_14", "ERROR")))
        self.assertEqual(fb[("EE0201001", A)]["colour"], "red")
        self.assertTrue(fb[("EE0201001", A)]["stored"])
        self.assertEqual(fb[("EE0201001", B)]["colour"], "black")
        self.assertFalse(fb[("EE0201001", B)]["stored"])

    def test_unknown_code_uses_the_printed_colour_or_says_unknown(self):
        fb = corr.read_feedback(_feedback((A, "KR_NEW_1", "ERROR_BLUE"), (B, "KR_NEW_2", "ERROR")))
        self.assertEqual(fb[("EE0201001", A)]["colour"], "blue")
        self.assertIsNone(fb[("EE0201001", B)]["stored"])

    def test_report_joins_the_payroll_source(self):
        data = _input()
        data["payments"][1].update(recipient_name="Test Person", payroll_run_id=9, employee_id=134)
        rows = corr.report(_feedback((B, "KR_XBRL_VALJAMAKSED_14", "ERROR_BLACK"), (A, "KR_ISIK_3", "WARNING")), data)
        self.assertEqual(rows[0]["line_id"], B)
        self.assertEqual((rows[0]["recipient_name"], rows[0]["payroll_run_id"], rows[0]["employee_id"]), ("Test Person", 9, 134))
        self.assertIn("new payment (R)", rows[0]["next_step"])
        self.assertEqual(rows[1]["colour"], "yellow")


class PlanTest(unittest.TestCase):
    def _state(self, *history):
        return corr.emta_state(list(history))

    def test_nothing_changed_nothing_to_send(self):
        state = self._state((_sent(ACCEPTED_INPUT), _feedback()))
        result = corr.plan(_input(), state)
        self.assertTrue(result["nothing_to_send"])

    def test_changed_payment_is_m_removed_is_t_new_is_r(self):
        state = self._state((_sent(ACCEPTED_INPUT), _feedback()))
        current = _input()
        current["payments"][0]["calculation_date"] = "2026-10-30"
        current["payments"].pop(1)
        current["payments"].append({**ACCEPTED_INPUT["payments"][1], "line_id": "Payroll-10-E134"})
        result = corr.plan(current, state)
        actions = {p["line_id"]: p["action"] for p in result["corrections"]["payments"]}
        self.assertEqual(actions, {A: "M", B: "T", "Payroll-10-E134": "R"})
        self.assertEqual(result["corrections"]["taxation_period"], "2026-11")
        # The corrections file is a valid generator input.
        self.assertEqual(apa.validate(result["corrections"]), [])
        xml = apa.generate_tsd_apa(result["corrections"])
        self.assertEqual({p["line_id"]: p["action"] for p in corr.read_sent(xml)}, actions)

    def test_a_black_payment_is_sent_again_as_r(self):
        state = self._state((_sent(ACCEPTED_INPUT), _feedback((B, "KR_XBRL_VALJAMAKSED_14", "ERROR_BLACK"))))
        result = corr.plan(_input(), state)
        self.assertEqual([(p["line_id"], p["action"]) for p in result["corrections"]["payments"]], [(B, "R")])

    def test_a_red_payment_unchanged_is_reported_not_resent(self):
        state = self._state((_sent(ACCEPTED_INPUT), _feedback((A, "KR_TM_4", "ERROR_RED"))))
        result = corr.plan(_input(), state)
        self.assertTrue(result["nothing_to_send"])
        line = next(s for s in result["summary"] if s["line_id"] == A)
        self.assertIn("KR_TM_4", line["why"])

    def test_a_fixed_red_payment_is_m_and_clears_after_ok(self):
        state = self._state((_sent(ACCEPTED_INPUT), _feedback((A, "KR_TM_4", "ERROR_RED"))))
        fixed = _input()
        fixed["payments"][0]["calculation_date"] = "2026-10-30"
        result = corr.plan(fixed, state)
        self.assertEqual([(p["line_id"], p["action"]) for p in result["corrections"]["payments"]], [(A, "M")])
        state2 = self._state((_sent(ACCEPTED_INPUT), _feedback((A, "KR_TM_4", "ERROR_RED"))),
                             (apa.generate_tsd_apa(result["corrections"]), _feedback()))
        self.assertNotIn(("EE0201001", A), state2["issues"])
        self.assertTrue(corr.plan(fixed, state2)["nothing_to_send"])

    def test_a_cancelled_line_id_cannot_come_back(self):
        cancel = _input(taxation_period="2026-11", payments=[{"line_id": B, "action": "T"}])
        state = self._state((_sent(ACCEPTED_INPUT), _feedback()), (apa.generate_tsd_apa(cancel), _feedback()))
        with self.assertRaises(corr.CorrectionError) as err:
            corr.plan(_input(), state)
        self.assertIn("new line_id", str(err.exception))

    def test_a_file_without_feedback_is_refused(self):
        with self.assertRaises(corr.CorrectionError) as err:
            corr.emta_state([(_sent(ACCEPTED_INPUT), None)])
        self.assertIn("no feedback", str(err.exception))

    def test_a_refused_file_stored_nothing(self):
        refused = ('<processing result="ERROR"><entryHeader><entryNumber>EE0201001</entryNumber><validations>'
                   "<validation><errorLevel>ERROR</errorLevel><errorCode>KR_VALIDATE_XBRL_FILE_6</errorCode></validation>"
                   "</validations></entryHeader></processing>")
        state = self._state((_sent(ACCEPTED_INPUT), refused))
        self.assertEqual(state["live"], {})
        result = corr.plan(_input(), state)
        self.assertEqual({p["action"] for p in result["corrections"]["payments"]}, {"R"})

    def test_late_cancellation_of_a_taxed_payment_is_refused(self):
        state = self._state((_sent(ACCEPTED_INPUT), _feedback()))
        current = _input(payments=[ACCEPTED_INPUT["payments"][0]])
        with self.assertRaises(corr.CorrectionError) as err:
            corr.plan(current, state, today=date(2028, 3, 1))
        self.assertIn("KR_XBRL_VALJAMAKSED_8", str(err.exception))
        self.assertEqual(corr.plan(current, state, today=date(2026, 12, 1))["corrections"]["payments"][0]["action"], "T")


if __name__ == "__main__":
    unittest.main()
