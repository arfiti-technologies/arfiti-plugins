#!/usr/bin/env python3
"""tsd_apa_corrections.py — what EMTA holds for a TSD month, what its feedback means, and the correction file.

Data-based TSD (APA) is corrected payment by payment: R adds, M replaces a
stored payment (whole payment, same line id), T cancels one (EMTA rules
KR_XBRL_VALJAMAKSED_4/5/6). Which action a payment needs depends on what EMTA
actually stored, and that depends on every earlier file's feedback:

  black  (MUST)     not stored          → fix and send again as R
  blue   (SININE)   stored, not counted → fix and send as M
  red    (PUNANE)   stored, blocks the declaration → fix and send as M
  yellow (KOLLANE)  stored, a warning   → nothing required

A rule's colour comes from its code (EMTA's business rules,
schemas/apa-tsd/rule_categories.json); the colour EMTA prints is used when a
code is not in the table, and a payment whose storage cannot be told is
reported, never guessed.

Two modes:

  report:   python3 tsd_apa_corrections.py report --feedback FB.xml --input INPUT.json
            Each payment's outcome in words, joined to the input's payroll
            source (line_id, recipient_name, payroll_run_id, employee_id).

  plan:     python3 tsd_apa_corrections.py plan --current CURRENT.json \\
                --sent FILE1.xml --feedback FB1.xml [--sent FILE2.xml --feedback FB2.xml ...] \\
                [--output DIR] [--today YYYY-MM-DD]
            Rebuilds what EMTA holds from every file sent for the month (in
            order, each with its feedback) and compares it with the current
            payroll data: new → R, changed or still failing → M, removed → T,
            same → left out. Writes corrections JSON for generate_tsd_apa.py.

Refused, with the reason: a file without its feedback (EMTA has not answered
yet, so what it stored is unknown); a payment whose line id EMTA cancelled
earlier (R refuses any line id it has ever had: give the payment a new
line_id); a cancellation EMTA no longer allows (KR_XBRL_VALJAMAKSED_8).
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from generate_tsd_apa import (  # noqa: E402
    COUNTRY_ROLES, DEFAULT_SECTION, TAX_FIELDS, UNPREFIXED_CODE_TYPES, D, taxation_period, validate,
)

RULES_PATH = HERE / "schemas" / "apa-tsd" / "rule_categories.json"
NS = {
    "xbrli": "http://www.xbrl.org/2003/instance",
    "gl-cor": "http://www.xbrl.org/int/gl/cor/2015-03-25",
    "gl-bus": "http://www.xbrl.org/int/gl/bus/2015-03-25",
}
PRINTED_COLOURS = {"ERROR_BLACK": "black", "ERROR_RED": "red", "ERROR_BLUE": "blue", "WARNING": "yellow"}
STORED = {"red", "blue", "yellow", "ok"}
TAX_KEY_BY_CODE = {code: key for key, code in TAX_FIELDS}
COUNTRY_KEY_BY_ROLE = {role: key for key, role, _schema in COUNTRY_ROLES}
#: Fields compared as text (codes and dates); the rest are amounts.
TEXT_FIELDS = ("payment_type_code", "payment_date", "calculation_date", "recipient_code")
CODE_FIELDS = ("recipient_code_type",) + tuple(key for key, _role, _schema in COUNTRY_ROLES)
#: Comparable fields of a payment (what M replaces).
FIELDS = (TEXT_FIELDS + ("recipient_country",) + CODE_FIELDS
          + ("gross", "social_tax_base") + tuple(key for key, _ in TAX_FIELDS))
NEXT_STEP = {
    "black": "not stored: fix the payroll data and send it again as a new payment (R)",
    "blue": "stored but its taxes are not counted: fix and send it again with action M",
    "red": "stored, but the declaration cannot be confirmed until it is fixed: fix and send with action M",
    "yellow": "stored; a warning only",
    "ok": "stored",
    "unknown": "EMTA's answer does not say whether it was stored: check the import report in e-MTA",
}


class CorrectionError(Exception):
    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def load_rules() -> Dict[str, str]:
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))["rules"]


# --- reading what was sent ------------------------------------------------------

def _t(elem, path: str) -> Optional[str]:
    found = elem.find(path, NS)
    return found.text.strip() if found is not None and found.text else None


def read_sent(xml: str) -> List[Dict[str, Any]]:
    """The payments of a sent APA file, in generate_tsd_apa's input shape (with their action)."""
    root = ET.fromstring(xml.encode("utf-8"))
    payments: List[Dict[str, Any]] = []
    for header in root.iterfind(".//gl-cor:entryHeader", NS):
        section = _t(header, "gl-cor:entryNumber") or DEFAULT_SECTION
        for detail in header.iterfind("gl-cor:entryDetail", NS):
            p: Dict[str, Any] = {"line_id": _t(detail, "gl-cor:lineNumber"), "section": section}
            for sub in detail.iterfind("gl-cor:account/gl-cor:accountSub", NS):
                kind, value = _t(sub, "gl-cor:accountSubType"), _t(sub, "gl-cor:accountSubID")
                role = _t(sub, "gl-cor:segmentParentTuple/gl-cor:parentSubaccountCode")
                if kind and kind.startswith("TOIMINGUTYYP"):
                    p["action"] = value
                elif kind and kind.startswith("VALJAMLIIK"):
                    p["payment_type_code"] = value
                elif role in COUNTRY_KEY_BY_ROLE:
                    p[COUNTRY_KEY_BY_ROLE[role]] = value
            if p.get("action") == "T":
                payments.append(p)
                continue
            p["gross"] = _t(detail, "gl-cor:amount")
            code = _t(detail, "gl-cor:identifierReference/gl-cor:identifierCode") or ""
            code_type = _t(detail, "gl-cor:identifierReference/gl-cor:identifierDescription") or "ISIKUKOOD"
            p["recipient_code_type"] = code_type
            if code_type in UNPREFIXED_CODE_TYPES:
                p["recipient_code"] = code
            else:
                p["recipient_country"], p["recipient_code"] = code[:2], code[2:]
            p["payment_date"] = _t(detail, "gl-cor:documentDate")
            items = []
            for m in detail.iterfind("gl-bus:measurable", NS):
                if _t(m, "gl-bus:measurableID") == "TSD01":
                    p["calculation_date"] = _t(m, "gl-bus:measurableStartDateTime")
                    continue
                description, quantity = _t(m, "gl-bus:measurableDescription"), _t(m, "gl-bus:measurableQuantity")
                if description == "TSD_SMVM":
                    p["social_tax_base"] = quantity
                elif description and description.startswith("MVT_"):
                    items.append({"code": description[4:], "amount": quantity})
            if items:
                p["tax_free_items"] = items
            for tax in detail.iterfind("gl-cor:taxes", NS):
                key = TAX_KEY_BY_CODE.get(_t(tax, "gl-cor:taxCode") or "")
                if key:
                    p[key] = _t(tax, "gl-cor:taxAmount")
            payments.append(p)
    return payments


# --- reading EMTA's feedback ----------------------------------------------------

def read_feedback(xml: str, rules: Optional[Dict[str, str]] = None) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Per (section, line id): colour, whether stored, and EMTA's messages."""
    rules = load_rules() if rules is None else rules
    root = ET.fromstring(xml.encode("utf-8"))
    if root.tag != "processing":
        raise CorrectionError([f"not an EMTA feedback report (root {root.tag})"])
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def entry(section, line_id):
        return out.setdefault((section, line_id), {"colour": "ok", "messages": []})

    rank = ["ok", "yellow", "unknown", "blue", "red", "black"]
    for header in root.findall("entryHeader"):
        section = (header.findtext("entryNumber") or DEFAULT_SECTION).strip()
        for validation in header.findall("validations/validation"):
            level = (validation.findtext("errorLevel") or "OK").strip()
            for ref in validation.findall("lineReferences/lineReference"):
                e = entry(section, (ref.findtext("lineInternalId") or "").strip())
                if level == "WARNING" and rank.index(e["colour"]) < rank.index("yellow"):
                    e["colour"] = "yellow"
        for detail in header.findall("responseData/entryDetail"):
            line_id = (detail.findtext("lineReferences/lineReference/lineInternalId") or "").strip()
            e = entry(section, line_id)
            for data in detail.findall("data"):
                code = (data.findtext("code") or "").strip()
                if code.startswith("TSD_"):
                    continue
                printed = (data.findtext("description") or "").strip()
                colour = rules.get(code) or PRINTED_COLOURS.get(printed) or "unknown"
                e["messages"].append({"code": code, "colour": colour,
                                      "text": (data.findtext("info") or "").strip(),
                                      "text_en": (data.findtext("info_EN") or "").strip()})
                if rank.index(colour) > rank.index(e["colour"]):
                    e["colour"] = colour
    file_errors = [(v.findtext("errorCode") or "").strip()
                   for h in root.findall("entryHeader") for v in h.findall("validations/validation")
                   if not v.findall("lineReferences/lineReference") and (v.findtext("errorLevel") or "OK") != "OK"]
    if root.get("result") == "ERROR" and file_errors and not out:
        # The whole file was refused: nothing in it was stored.
        out[("*", "*")] = {"colour": "black", "messages": [{"code": c, "colour": "black", "text": "", "text_en": ""}
                                                           for c in file_errors]}
    for e in out.values():
        e["stored"] = None if e["colour"] == "unknown" else e["colour"] in STORED
    return out


# --- what EMTA holds --------------------------------------------------------------

def emta_state(history: List[Tuple[str, Optional[str]]], rules=None) -> Dict[str, Any]:
    """Replay every (sent file, feedback) of a month: live payments, cancelled ids, open issues."""
    live: Dict[Tuple[str, str], Dict[str, Any]] = {}
    issues: Dict[Tuple[str, str], Dict[str, Any]] = {}
    ever: set = set()
    cancelled: set = set()
    errors: List[str] = []
    for n, (sent, feedback) in enumerate(history, start=1):
        if feedback is None:
            errors.append(f"file {n} has no feedback from EMTA yet; what it stored is unknown "
                          "(fetch it with tax_return.sync_status first)")
            continue
        outcome = read_feedback(feedback, rules)
        whole_file_refused = ("*", "*") in outcome
        for p in read_sent(sent):
            key = (p.get("section") or DEFAULT_SECTION, p["line_id"])
            result = {"colour": "black", "stored": False} if whole_file_refused else outcome.get(key, {"colour": "ok", "stored": True, "messages": []})
            if result["stored"] is None:
                errors.append(f"{key[1]} in file {n}: EMTA's answer does not say whether it was stored; "
                              "check the import report in e-MTA")
                continue
            if not result["stored"]:
                continue
            ever.add(key)
            if p.get("action") == "T":
                live.pop(key, None)
                issues.pop(key, None)
                cancelled.add(key)
            else:
                live[key] = p
                if result["colour"] in ("red", "blue"):
                    issues[key] = result
                else:
                    issues.pop(key, None)
    if errors:
        raise CorrectionError(errors)
    return {"live": live, "issues": issues, "ever": ever, "cancelled": cancelled}


# --- the plan -------------------------------------------------------------------

def _norm(p: Dict[str, Any]) -> Tuple:
    def value(field):
        v = p.get(field)
        if field == "recipient_country":
            # An MRR code carries no country; a personal code defaults to Estonian.
            if (p.get("recipient_code_type") or "ISIKUKOOD") in UNPREFIXED_CODE_TYPES:
                return ""
            return (v or "EE").upper()
        if field == "recipient_code_type":
            return str(v or "ISIKUKOOD")
        if field in CODE_FIELDS:
            return str(v or "").upper()
        if field == "social_tax_base" and v in (None, ""):
            v = p.get("gross")
        if field in TEXT_FIELDS:
            return str(v or "")
        return D(v if v not in (None, "") else 0)
    items = tuple(sorted((str(i.get("code")), D(i.get("amount"))) for i in p.get("tax_free_items") or []))
    return tuple(value(f) for f in FIELDS) + (items,)


def _cancel_refused(period: Tuple[int, int], payment: Dict[str, Any], today: date) -> bool:
    """KR_XBRL_VALJAMAKSED_8 for resident recipients with income tax."""
    if D(payment.get("income_tax") or 0) == 0:
        return False
    year = period[0]
    return year < today.year - 1 or (year == today.year - 1 and today > date(today.year, 2, 15))


def plan(current: Dict[str, Any], state: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    """Corrections input for generate_tsd_apa.py, plus a line-by-line summary."""
    today = today or date.today()
    errors = validate({**current, "payments": [{**p, "action": "R"} for p in current.get("payments") or []]})
    if errors:
        raise CorrectionError(errors)
    period = taxation_period(current)
    out: List[Dict[str, Any]] = []
    summary: List[Dict[str, Any]] = []
    problems: List[str] = []
    seen = set()
    for p in current["payments"]:
        key = (p.get("section") or DEFAULT_SECTION, p["line_id"])
        seen.add(key)
        stored = state["live"].get(key)
        if stored is None:
            if key in state["ever"]:
                problems.append(f"{key[1]}: EMTA cancelled this line id earlier and refuses it again "
                                "(KR_XBRL_VALJAMAKSED_4); give the payment a new line_id")
                continue
            out.append({**p, "action": "R"})
            summary.append({"line_id": key[1], "action": "R", "why": "not stored at EMTA"})
        elif _norm(p) != _norm(stored):
            out.append({**p, "action": "M"})
            summary.append({"line_id": key[1], "action": "M", "why": "changed since it was sent"})
        elif key in state["issues"]:
            codes = ", ".join(m["code"] for m in state["issues"][key].get("messages", []))
            summary.append({"line_id": key[1], "action": None,
                            "why": f"unchanged but EMTA still reports {codes}: change the payroll data first"})
        else:
            summary.append({"line_id": key[1], "action": None, "why": "same as stored"})
    for key, stored in state["live"].items():
        if key in seen:
            continue
        if period and _cancel_refused(period, stored, today):
            problems.append(f"{key[1]}: EMTA no longer allows cancelling this payment (KR_XBRL_VALJAMAKSED_8)")
            continue
        out.append({"line_id": key[1], "section": key[0], "action": "T"})
        summary.append({"line_id": key[1], "action": "T", "why": "no longer in the payroll data"})
    if problems:
        raise CorrectionError(problems)
    corrections = {k: v for k, v in current.items() if k != "payments"}
    if period:
        corrections.setdefault("taxation_period", f"{period[0]}-{period[1]:02d}")
    corrections["payments"] = out
    return {"corrections": corrections, "summary": summary, "nothing_to_send": not out}


def report(feedback_xml: str, data: Optional[Dict[str, Any]] = None, rules=None) -> List[Dict[str, Any]]:
    """EMTA's outcome per payment, joined to the input's payroll source when given."""
    outcome = read_feedback(feedback_xml, rules)
    source = {(p.get("section") or DEFAULT_SECTION, p.get("line_id")): p for p in (data or {}).get("payments") or []}
    rows = []
    for key, result in outcome.items():
        p = source.get(key, {})
        rows.append({
            "line_id": key[1], "section": key[0],
            "recipient_name": p.get("recipient_name"), "payroll_run_id": p.get("payroll_run_id"),
            "employee_id": p.get("employee_id"),
            "colour": result["colour"], "stored": result["stored"],
            "next_step": NEXT_STEP.get(result["colour"], NEXT_STEP["unknown"]),
            "messages": result["messages"],
        })
    order = {"black": 0, "red": 1, "blue": 2, "unknown": 3, "yellow": 4, "ok": 5}
    return sorted(rows, key=lambda r: (order.get(r["colour"], 9), r["line_id"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("report")
    r.add_argument("--feedback", required=True)
    r.add_argument("--input")
    pl = sub.add_parser("plan")
    pl.add_argument("--current", required=True)
    pl.add_argument("--sent", action="append", default=[])
    pl.add_argument("--feedback", action="append", default=[])
    pl.add_argument("--output")
    pl.add_argument("--today")
    args = parser.parse_args()
    try:
        if args.mode == "report":
            data = json.loads(Path(args.input).read_text(encoding="utf-8")) if args.input else None
            print(json.dumps(report(Path(args.feedback).read_text(encoding="utf-8"), data), ensure_ascii=False, indent=2))
            return
        if len(args.sent) != len(args.feedback):
            raise CorrectionError(["give one --feedback per --sent, in the order the files were sent"])
        history = [(Path(s).read_text(encoding="utf-8"), Path(f).read_text(encoding="utf-8"))
                   for s, f in zip(args.sent, args.feedback)]
        current = json.loads(Path(args.current).read_text(encoding="utf-8"))
        result = plan(current, emta_state(history), date.fromisoformat(args.today) if args.today else None)
    except CorrectionError as exc:
        for e in exc.errors:
            print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    if args.output:
        target = Path(args.output) / f"tsd_apa_corrections_{current['regcode']}.json"
        target.write_text(json.dumps(result["corrections"], ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"wrote {target}")
    print(json.dumps({"summary": result["summary"], "nothing_to_send": result["nothing_to_send"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
