"""
Single source of truth for allowed Tally ledger names (Indirect Expenses — Olive Koramangala).

Only strings in LEDGER_CATEGORIES may be emitted as final classifications (plus REVIEW_TOKEN elsewhere).
Update this list if Tally ledgers change; keep spelling identical to Tally.
"""

# Full union of ledgers visible across the two Group Summary screenshots (scroll positions differ).
LEDGER_CATEGORIES: list[str] = [
    "Audit Fee",
    "Commission on Credit Card",
    "Consumables - Guest Supplies",
    "Consumables - Housekeeping",
    "FOOD EXPENSES - GUEST SUPPLY",
    "G & A Bank Charges",
    "G & A - Commission (OTA)",
    "G & A - Insurance Charges",
    "G & A - Laundry",
    "G & A Software Charges",
    "Local Conveyance",
    "Miscellaneous Exp.",
    "Operating Fee",
    "Printing and Stationary",
    "Rent -Vending Machine",
    "R&M - Building",
    "R&M - Diesel Generator",
    "R&M - Electricals",
    "R&M - Fire & Safety",
    "R&M - Lift",
    "R&M - Pest Control",
    "Round Off",
    "Salary -Bonus",
    "Security Manpower Charges",
    "Service Fee@2%",
    "Staff - Housekeeping",
    "Staff Salary",
    "Staff - Security",
    "Staff - Uniform",
    "Staff Welfare",
    "Utility - Diesel",
    "Utility - Electricity",
    "Utility - Internet",
    "Utility - Water",
    "Waste Disposal Charges",
]

# Synonyms for column detection (case-insensitive substring match on header cells).
DESCRIPTION_HEADER_ALIASES: tuple[str, ...] = (
    "description",
    "expense description",
    "particulars",
    "narration",
)

# Workbook column that receives the classifier output (must match your petty cash sheet).
NATURE_OF_EXPENSE_HEADER_ALIASES: tuple[str, ...] = (
    "nature of expense",
    "nature of expenses",
)

REVIEW_TOKEN = "REVIEW"
