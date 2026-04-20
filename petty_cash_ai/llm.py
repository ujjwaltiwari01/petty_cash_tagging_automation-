from __future__ import annotations

import json
import os
import re
from difflib import get_close_matches
from collections.abc import Callable
from typing import Any

import anthropic

# Sonnet-class: best balance of accuracy vs cost for petty-cash → strict ledger mapping.
# `claude-sonnet-4-20250514` is deprecated (retire 2026-06-15); default to current Sonnet 4.6.
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"


def _anonymize(text: str) -> str:
    return re.sub(r"\d[\d,\.]*", "#", str(text))


SYSTEM_CLASSIFIER = """You are an expert bookkeeper for Olive hospitality petty cash.

Map each line to exactly ONE allowed Tally ledger (Indirect Expenses). Use every field given (date, amount, bill flag, vendor). The tool enum is authoritative: never invent a ledger name; if two ledgers seem close, pick the one that best matches how Olive reviewers labelled similar lines on recent petty-cash exports.

Treat common typos as the obvious word (e.g. purchese→purchase, petroluem→petroleum, vegitable→vegetable, refiling→refilling, potar/potar charges→porter, puchased→purchased, consumbales→consumables).

Olive reviewer alignment (manually labelled sheets: BTM + Indira Nagar 100ft + Indira Nagar Metro Himalayan Inn — mirror this judgement when wording matches):
- Porter / porter charger / dispenser / “potar” / business-card porter / small staff travel to a venue (e.g. town hall) → **Local Conveyance** even when spelling is broken.
- Guest-facing breakfast/delight from a restaurant, multi-day milk for rooms, packaged drinking water for guests, “guest delight” supplies → **Consumables - Guest Supplies** when booked as room/guest provision (reviewers chose this for lines like Guest Breakfast with veg-restaurant payee, days milk purchased, Aqyaaone-style packaged water).
- Vegetables / meat / bread bought for kitchen production (not framed as guest breakfast/delight) → **FOOD EXPENSES - GUEST SUPPLY**; if the line clearly says staff-only food or staff town-hall expenses → **Staff Welfare**.
- Room freshener/freshner, toilet rolls, mosquito spray, housekeeping consumables, front-office essentials for HK → **Consumables - Housekeeping**.
- Plumbing items, WC rackbolt / leakage, water pipe, health faucet, small baskets, shook & pop / light bits from hardware or sanitary stores → **R&M - Building**.
- Wi‑Fi renewal with ISP-style payee (e.g. ION), router configuration / IT vendor for on-prem connectivity gear, small electrical maintenance parts (e.g. geyser coil) → **R&M - Electricals** on these Olive exports (prefer this over Utility - Internet when the description matches those training rows).
- Diesel or petrol at a fuel station (Bharat Petroleum, HP, etc.) → **Utility - Diesel**.
- Toner refill, printer cartridge, envelopes, stationery shop → **Printing and Stationary**.
- Staff food, staff town-hall / event envelopes, staff grocery → **Staff Welfare**.
- Gardener / garden maintenance line items billed as upkeep → **R&M - Building** when treated like property upkeep on similar sheets.
- Garbage / solid waste collection → **Waste Disposal Charges** (there is no “R&M - Waste Management” in the enum).

General guidelines (short or generic text):
- Plumbing, WC/toilet, pipes, faucets, sanitary hardware, leakage repair, rackbolts, handles, hardware/plumbing/sanitary stores → **R&M - Building** unless clearly a utilities metered supply.
- Toner, printer, cartridge, refilling, IT shop for office print → **Printing and Stationary**.
- Pure ISP broadband subscription described only as internet bill (no Wi‑Fi renewal / router wording) → **Utility - Internet** when that is the clearer fit.
- Diesel, genset fuel, petrol pump fuel → **Utility - Diesel** (include bike petrol at a pump).
- Groceries, packaged water, toilet rolls, room supplies for guests → **Consumables - Guest Supplies** unless clearly HK-only → **Consumables - Housekeeping**.
- LPG / gas cylinder for kitchen → **Miscellaneous Exp.** or **Consumables - Housekeeping** by context.

You must call the tool **pick_expense_ledger** with exactly one `ledger` value from the allowed enum."""


def _ledger_tool_schema(ledger: list[str]) -> dict[str, Any]:
    return {
        "name": "pick_expense_ledger",
        "description": "Submit the single best Tally indirect-expense ledger for this petty cash line.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ledger": {
                    "type": "string",
                    "enum": list(ledger),
                    "description": "Exact ledger name from the chart of accounts.",
                },
            },
            "required": ["ledger"],
        },
    }


def _anthropic_api_key() -> str:
    raw = (
        os.environ.get("ANTHROPIC_API_KEY", "")
        or os.environ.get("ANTROPIC_API_KEY", "")
        or os.environ.get("ANTORPIC_API_KEY", "")
    )
    key = str(raw).strip().strip('"').strip("'")
    low = key.lower()
    # Paste mistake: "...AAclaude API - sk-ant-api03-..."
    if "claude api" in low:
        key = key[: low.index("claude api")].strip()
    # Duplicate full key glued together
    if key.startswith("sk-ant-"):
        second = key.find("sk-ant-", 1)
        if second > 0:
            key = key[:second].strip()
    return key


def _client() -> anthropic.Anthropic:
    key = _anthropic_api_key()
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    return anthropic.Anthropic(api_key=key)


def _model_name(model: str | None) -> str:
    return (model or os.environ.get("ANTHROPIC_MODEL", "") or DEFAULT_ANTHROPIC_MODEL).strip()


def classify_expense_row(
    context_block: str,
    ledger: list[str],
    *,
    model: str | None = None,
    anonymize: bool | None = None,
    on_phase: Callable[[str], None] | None = None,
) -> tuple[str | None, str]:
    """
    Claude with forced tool use so `ledger` is always one of the allowed enum strings when the call succeeds.
    """
    if not ledger:
        return None, ""

    if anonymize is None:
        anonymize = os.environ.get("ANONYMIZE_DESCRIPTIONS", "").lower() in ("1", "true", "yes")

    block = _anonymize(context_block) if anonymize else str(context_block).strip()
    user = f"Expense row (all fields):\n{block}\n\nCall pick_expense_ledger with the best ledger."
    model_name = _model_name(model)

    try:
        if on_phase:
            on_phase("Claude: sending row (tool pick)…")
        client = _client()
        resp = client.messages.create(
            model=model_name,
            max_tokens=512,
            system=SYSTEM_CLASSIFIER,
            tools=[_ledger_tool_schema(ledger)],
            tool_choice={"type": "tool", "name": "pick_expense_ledger"},
            messages=[{"role": "user", "content": user}],
        )
        if on_phase:
            on_phase("Claude: response received, reading tool output…")
    except Exception as e:
        return None, f"claude_error:{e!s}"

    def _tool_input_dict(block: object) -> dict:
        inp = getattr(block, "input", None)
        if isinstance(inp, dict):
            return inp
        if inp is not None and hasattr(inp, "model_dump"):
            try:
                return inp.model_dump()
            except Exception:
                pass
        return {}

    raw_parts: list[str] = []
    for b in resp.content:
        if b.type == "tool_use" and b.name == "pick_expense_ledger":
            tin = _tool_input_dict(b)
            raw_parts.append(json.dumps(tin, ensure_ascii=False))
            pick = tin.get("ledger")
            if isinstance(pick, str) and pick in ledger:
                return pick, "|".join(raw_parts)
            if isinstance(pick, str):
                close = get_close_matches(pick, ledger, n=1, cutoff=0.92)
                if close:
                    return close[0], "|".join(raw_parts) + f"→normalized:{close[0]}"
        if b.type == "text":
            raw_parts.append(getattr(b, "text", "") or "")

    text_blob = "\n".join(raw_parts)
    try:
        start = text_blob.find("{")
        end = text_blob.rfind("}") + 1
        if start >= 0 and end > start:
            obj = json.loads(text_blob[start:end])
            pick = obj.get("ledger")
            if isinstance(pick, str) and pick in ledger:
                return pick, text_blob
    except json.JSONDecodeError:
        pass
    return None, text_blob or "empty"


def classify_restricted(
    description: str,
    options: list[str],
    *,
    model: str | None = None,
    anonymize: bool | None = None,
    on_phase: Callable[[str], None] | None = None,
) -> str:
    """Text fallback via Claude: one exact ledger name from the list, or UNKNOWN."""
    if not options:
        return "UNKNOWN"

    if anonymize is None:
        anonymize = os.environ.get("ANONYMIZE_DESCRIPTIONS", "").lower() in ("1", "true", "yes")

    desc = _anonymize(description) if anonymize else str(description).strip()
    opts = "\n".join(f"{i + 1}. {o}" for i, o in enumerate(options))
    system = (
        SYSTEM_CLASSIFIER
        + "\n\nFor this fallback, reply with ONLY one exact ledger name from the numbered list, or UNKNOWN. No other text."
    )
    user = f"Options:\n{opts}\n\nRow:\n{desc}\n\nOutput (one line):"
    model_name = _model_name(model)

    try:
        if on_phase:
            on_phase("Claude: text fallback (single ledger name)…")
        client = _client()
        resp = client.messages.create(
            model=model_name,
            max_tokens=128,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        if on_phase:
            on_phase("Claude: text fallback response received…")
    except Exception:
        return "UNKNOWN"

    lines: list[str] = []
    for b in resp.content:
        if b.type == "text":
            lines.append((getattr(b, "text", "") or "").strip())
    out = "\n".join(lines).strip().splitlines()[0].strip() if lines else ""
    return out or "UNKNOWN"
