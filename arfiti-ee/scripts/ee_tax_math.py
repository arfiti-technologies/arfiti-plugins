"""ee_tax_math.py — the one place the Estonian payroll arithmetic is written.

Two scripts use it, so the books and the declaration cannot drift apart:

  - calculate_payroll.py works out every figure of a payroll run with these
    functions, using the rates in force (the company's payroll_tax_jurisdictions
    rows and EMTA's payment-type matrix).
  - generate_tsd_apa.py checks the amounts a TSD input states with the same
    functions before it writes the file (the 0.02 pre-check), using the rates the
    matrix states (binding), and for what the matrix does not hold the rates
    the input states or, for input built by hand, CHECK_DEFAULTS.

Every amount is rounded to the cent per payment, half up. Income tax is worked
out on the payment after the funded pension, the employee's unemployment
insurance and the tax-free income used on it.

Rates are inputs here, never decided here. CHECK_DEFAULTS are only the
generator's fallback for an input that states no rate; calculate_payroll.py
never uses them, and it writes the rates it applied into the TSD input
(payments[].check_rates, basic_exemption_monthly_max) so the generator checks
with those.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Optional

CENT = Decimal("0.01")
ZERO = Decimal("0")

# The generator's check falls back to these only when its input states no rate
# (input written by hand rather than by calculate_payroll.py). EMTA checks the
# file against the real rates on import in any case.
CHECK_DEFAULTS = {
    "social_tax": Decimal("0.33"),
    "income_tax": Decimal("0.22"),
    "unemployment_employee": Decimal("0.016"),
    "unemployment_employer": Decimal("0.008"),
    # Monthly maximum of the general basic exemption (code 610) per person per payer.
    "basic_exemption_monthly_max": Decimal("700.00"),
}

# How far a stated amount may differ from the recomputed one before the
# generator refuses the file.
TOLERANCE = Decimal("0.02")


def money(value: Decimal) -> Decimal:
    """Round to the cent, half up (EMTA rounds each payment's figures this way)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def rate_amount(base: Decimal, rate: Decimal) -> Decimal:
    """base × rate, to the cent: pension, unemployment insurance and social tax."""
    return money(base * rate)


def exemption_room(gross: Decimal, pension: Decimal, unemployment_employee: Decimal) -> Decimal:
    """The most tax-free income a payment can carry: gross − pension − employee unemployment (KR_MVT_08)."""
    return gross - pension - unemployment_employee


def taxable_income(gross: Decimal, pension: Decimal, unemployment_employee: Decimal,
                   exempt: Decimal) -> Decimal:
    """Income-tax base of a payment, never below zero."""
    return max(exemption_room(gross, pension, unemployment_employee) - exempt, ZERO)


def income_tax(gross: Decimal, pension: Decimal, unemployment_employee: Decimal,
               exempt: Decimal, rate: Decimal) -> Decimal:
    """Income tax of a payment, to the cent (KR_TM_4)."""
    return money(taxable_income(gross, pension, unemployment_employee, exempt) * rate)


def full_basic_exemption(cap: Decimal, room: Decimal) -> Decimal:
    """The basic exemption when the person applied for the full monthly amount: up to the cap, within the room."""
    return max(min(cap, room), ZERO)


def exemption_total_over_cap(amounts: Iterable[Decimal], cap: Decimal) -> Optional[Decimal]:
    """A person's basic-exemption total for the month when it exceeds the cap (KR_KOOND_02), else None."""
    total = sum(amounts, ZERO)
    return total if total > cap else None


def differs(stated: Decimal, expected: Decimal) -> bool:
    """True when a stated amount is further than TOLERANCE from the recomputed one."""
    return abs(stated - expected) > TOLERANCE
