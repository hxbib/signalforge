"""Tax and shipping estimate for the winning offer (docs/CONTRACT.md section 8). Always labelled an estimate.

region_for   one state-level lookup of the visitor's address (ipwho.is), memory only, never stored or logged
tax_for      state base sales-tax rate from a cited published table (app/estimate/tax_table.py), integer cents
shipping_for what the merchant's own shipping-policy page states, accepted only with a verified verbatim quote
build        the `result.estimate` object; a total only when both tax and shipping are known

Unknown stays unknown: no rate, charge or total is ever filled in from a default.
"""
from __future__ import annotations

import re
import threading
import time
from decimal import ROUND_HALF_UP, Decimal

from app.estimate import tax_table
from app.estimate.geo import region_for
from app.estimate.shipping import shipping_for
from app.estimate.states import STATES, region, valid_state

__all__ = ["BASIS", "STATES", "attach", "build", "region_for", "shipping_for", "tax_for", "valid_state"]

BASIS = "state base rate; local tax and category exemptions not included"
SHIPPING_LIMIT_S = 18.0   # the policy read gets this long inside build(); a slower read finishes in the background
_MAINLAND_ONLY = re.compile(r"\b(?:contiguous|continental|conterminous|mainland|lower[- ]48|"
                            r"48 (?:contiguous |continental )?states)\b", re.I)


def tax_for(state: str, item_cents: int) -> dict | None:
    """{"rate_pct", "cents", "basis", "as_of", "source"} at the state's base rate, or None when the state is not
    one of the 50 states or DC, the table has no rate for it, or the price is not a non-negative integer of cents.
    Decimal arithmetic, rounded half up to the cent."""
    code = valid_state(state)
    rate = tax_table.RATES.get(code) if code else None
    if rate is None or type(item_cents) is not int or item_cents < 0:
        return None
    percent = Decimal(rate)
    cents = (Decimal(item_cents) * percent / Decimal(100)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return {"rate_pct": float(percent), "cents": int(cents), "basis": BASIS, "as_of": tax_table.AS_OF,
            "source": tax_table.SOURCE}


def _unknown_shipping(note: str) -> dict:
    return {"status": "unknown", "cents": None, "threshold_cents": None, "quote": "", "url": None, "note": note,
            "read_at": None, "cached": False}


def _unavailable(note: str) -> dict:
    return {"status": "unavailable", "estimate": True, "region": None, "tax": None,
            "shipping": _unknown_shipping("No shipping policy was read."), "item_cents": None, "currency": None,
            "total_cents": None, "note": note}


def _note(where: dict | None, tax: dict | None, shipping: dict, total: int | None) -> str:
    """One sentence: what the figures include and what they leave out."""
    stated = {"free": "free standard shipping as stated on the merchant's shipping policy page",
              "flat": "the flat standard shipping charge stated on the merchant's shipping policy page",
              "free_over": "free standard shipping, because the item price is above the order amount stated on the "
                           "merchant's shipping policy page"}.get(shipping.get("status"))
    left_out = "local tax, category exemptions and any other merchant fees are not included"
    if total is not None:
        return f"Estimate only: the item price plus {where['name']} state base sales tax and {stated}; {left_out}."
    if tax is not None:
        return (f"Estimate only: {where['name']} state base sales tax is shown, but the shipping charge is not known, "
                f"so there is no total; {left_out}.")
    missing = "no sales-tax rate is on file for that state" if where else "no US state is known"
    if shipping.get("cents") is not None:
        return (f"Estimate only: shipping is shown as the merchant's shipping policy page states it, but {missing}, "
                f"so tax and a total are not estimated.")
    return f"Estimate only: {missing} and the shipping charge is not known, so neither tax nor a total is estimated."


def _build(run: dict, ip: str | None, state: str | None) -> dict:
    result = run.get("result") if isinstance(run, dict) else None
    winners = result.get("winners") if isinstance(result, dict) else None
    winner = winners[0] if isinstance(winners, list) and winners and isinstance(winners[0], dict) else None
    item = winner.get("item_cents") if winner else None
    if winner is None or type(item) is not int or item < 0:
        return _unavailable("There is no verified offer with a price to estimate tax and shipping for.")
    if winner.get("currency") != "USD":
        return _unavailable("Tax and shipping are estimated for US dollar offers only.")
    box: list[dict] = []

    def read_policy() -> None:
        try:
            box.append(shipping_for(winner, item))
        except Exception:
            box.append(_unknown_shipping("The merchant's shipping policy could not be read."))

    started = time.monotonic()
    worker = threading.Thread(target=read_policy, daemon=True, name="estimate-shipping")
    worker.start()                      # the policy read and the state lookup run side by side
    code = valid_state(state)
    where = region(code, "buyer") if code else region_for(ip)
    tax = tax_for(where["state"], item) if where else None
    worker.join(max(0.0, SHIPPING_LIMIT_S - (time.monotonic() - started)))
    shipping = box[0] if box else _unknown_shipping("The merchant's shipping policy could not be read in time.")
    if where and where["state"] in ("AK", "HI") and shipping.get("status") in ("free", "flat", "free_over") \
            and _MAINLAND_ONLY.search(shipping.get("quote") or ""):
        # the page states this for the contiguous states only: for Alaska and Hawaii the charge stays unknown
        shipping = {**shipping, "status": "unknown", "cents": None, "threshold_cents": None,
                    "note": f"The merchant's shipping policy states its standard shipping terms for the contiguous "
                            f"United States only; the charge to {where['name']} is not estimated."}
    charge = shipping.get("cents") if shipping.get("status") in ("free", "flat", "free_over") else None
    total = item + tax["cents"] + charge if tax is not None and type(charge) is int else None
    return {"status": "done", "estimate": True, "region": where, "tax": tax, "shipping": shipping,
            "item_cents": item, "currency": "USD", "total_cents": total, "note": _note(where, tax, shipping, total)}


def build(run: dict, ip: str | None, state: str | None = None) -> dict:
    """The `result.estimate` object for the run's first winner. `state` (a buyer-chosen two-letter code) wins over
    the address lookup. The address is used for that one lookup only and never appears in the output. Never raises."""
    try:
        return _build(run, ip, state)
    except Exception:
        return _unavailable("Tax and shipping could not be estimated just now.")


def attach(run: dict, estimate: dict) -> dict:
    """Write an estimate onto a run document: result.estimate, and the receipt of the policy-reading model call
    (when one was made) once into receipts.models, so the proof view lists every model call."""
    run["result"]["estimate"] = estimate
    receipt = (estimate.get("shipping") or {}).get("receipt")
    models = (run.get("receipts") or {}).get("models")
    if receipt and isinstance(models, list) and receipt not in models:
        models.append(receipt)
    return run
