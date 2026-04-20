"""Offline keyword rules when Claude is unavailable or returns no valid ledger."""

from __future__ import annotations

# Set True to apply keyword rules again. False = skip heuristics (memory + Claude only).
HEURISTICS_ENABLED = False


def guess_ledger(description: str, paid_to: str | None, ledger: set[str]) -> str | None:
    if not HEURISTICS_ENABLED:
        return None
    d = (description or "").strip().lower()
    p = (paid_to or "").strip().lower()

    def pick(name: str) -> str | None:
        return name if name in ledger else None

    if not d or d in ("nan", "none"):
        return None

    # Fuels (description or fuel station payee)
    if any(x in d for x in ("diesel", "petrol", "petroleum", "petroluem")):
        return pick("Utility - Diesel")
    if "hp " in p or "petroluem" in p or "petroleum" in p or "bharat" in p:
        if any(x in d for x in ("diesel", "petrol", "petroluem", "bike")):
            return pick("Utility - Diesel")

    # Staff food
    if "chicken" in d and "staff" in d:
        return pick("Staff Welfare")
    if "staff" in d and any(x in d for x in ("chicken", "bread", "food", "goan")):
        return pick("Staff Welfare")

    # Vegetables / kitchen supplies
    if "vegetable" in d or "chavan" in p:
        return pick("FOOD EXPENSES - GUEST SUPPLY")

    # Gas cylinder
    if "gas" in d and "cylinder" in d:
        return pick("Miscellaneous Exp.")
    if "mangesh" in p or "teli" in p:
        if "gas" in d or "cylinder" in d:
            return pick("Miscellaneous Exp.")

    # Packaged water / guest consumables
    if "water bottle" in d or "bottles" in d or "2 case" in d:
        return pick("Consumables - Guest Supplies")
    if "local vendor" in p and ("bottle" in d or "case" in d):
        return pick("Consumables - Guest Supplies")

    # A/C, fridge, electrical parts & electrical shops
    if any(x in d for x in ("a/c", "ac fixing", " ac ", "refrigerator", "capicitor", "capacitor", "electrical item")):
        return pick("R&M - Electricals")
    if "fixing" in d and ("room" in d or "a/c" in d or "ac" in d):
        return pick("R&M - Electricals")
    if any(x in p for x in ("inox", "samson", "electrical", "electronic hub", "mahalaxmi")):
        return pick("R&M - Electricals")
    if "khalid" in p or ("technician" in p and ("a/c" in d or "ac" in d or "fixing" in d)):
        return pick("R&M - Electricals")

    # Bakery bread (non-staff phrasing)
    if "milagris" in p or "bakery" in p:
        if "staff" in d:
            return pick("Staff Welfare")
        return pick("FOOD EXPENSES - GUEST SUPPLY")
    if "bread" in d or "goan" in d:
        return pick("FOOD EXPENSES - GUEST SUPPLY")

    if "chicken" in d:
        return pick("FOOD EXPENSES - GUEST SUPPLY")

    return None
