from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pandas as pd

from petty_cash_ai.categories import (
    DESCRIPTION_HEADER_ALIASES,
    NATURE_OF_EXPENSE_HEADER_ALIASES,
    REVIEW_TOKEN,
)


def normalize_text(s: str) -> str:
    s = str(s).strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def compound_memory_key(description: str, paid_to: str | None) -> str:
    """Stable key for memory: description, or description||payee when payee is present."""
    d = normalize_text(description)
    if not paid_to or not str(paid_to).strip():
        return d
    return f"{d}||{normalize_text(paid_to)}"


def _header_matches_description(h: str) -> bool:
    h = str(h).strip().lower()
    if not h:
        return False
    return any(alias in h for alias in DESCRIPTION_HEADER_ALIASES)


def _header_matches_paid_to(h: str) -> bool:
    h = str(h).strip().lower()
    if not h:
        return False
    if "paid" not in h:
        return False
    return " to" in h or h.endswith(" to") or " by" in h or h.endswith(" by")


def _header_matches_nature_of_expense(h: str) -> bool:
    h = str(h).strip().lower()
    if not h:
        return False
    return any(alias in h for alias in NATURE_OF_EXPENSE_HEADER_ALIASES)


@dataclass
class ParsedSheet:
    """Tabular petty-cash block extracted from a sheet that may have preamble rows."""

    data: pd.DataFrame
    header_row_0based: int
    description_column: str
    paid_to_column: str | None


def find_description_header_row(df_raw: pd.DataFrame) -> int | None:
    """Return 0-based index of the row whose cells contain the expense description header."""
    for i in range(len(df_raw)):
        row = df_raw.iloc[i]
        for val in row:
            if _header_matches_description(str(val)):
                return i
    return None


def parse_petty_cash_dataframe(df_raw: pd.DataFrame) -> ParsedSheet:
    header_row = find_description_header_row(df_raw)
    if header_row is None:
        raise ValueError(
            "Could not find a description column. Expected a header containing one of: "
            + ", ".join(DESCRIPTION_HEADER_ALIASES)
        )
    header_vals = [str(c).strip() if pd.notna(c) else "" for c in df_raw.iloc[header_row].tolist()]
    body = df_raw.iloc[header_row + 1 :].copy()
    body.columns = header_vals
    body = body.reset_index(drop=True)
    body = body.dropna(how="all")
    desc_col = None
    for c in body.columns:
        if _header_matches_description(str(c)):
            desc_col = str(c)
            break
    if desc_col is None:
        raise ValueError("Description column not found after header detection.")

    # Drop template rows that still have Sl No but no expense text (common in Olive sheets).
    desc_series = body[desc_col].map(lambda x: "" if pd.isna(x) else str(x).strip())
    skip_desc = {
        "",
        "nan",
        "none",
        "total",
        "grand total",
        "sub total",
        "subtotal",
    }
    keep = ~desc_series.str.lower().isin(skip_desc) & desc_series.ne("")
    body = body[keep].reset_index(drop=True)
    if body.empty:
        raise ValueError(
            "No expense rows found after removing blank description lines. "
            "Check that **Expense description** has text for each real line."
        )

    paid_col = None
    for c in body.columns:
        if _header_matches_paid_to(str(c)):
            paid_col = str(c)
            break
    return ParsedSheet(
        data=body,
        header_row_0based=header_row,
        description_column=desc_col,
        paid_to_column=paid_col,
    )


def load_petty_cash_excel(source: str | Path | BinaryIO) -> tuple[pd.DataFrame, ParsedSheet]:
    """Read full sheet as header=None, then parse the expense table."""
    df_raw = pd.read_excel(source, header=None, engine="openpyxl")
    parsed = parse_petty_cash_dataframe(df_raw)
    return df_raw, parsed


def find_amount_column(df: pd.DataFrame) -> str | None:
    """Detect the per-line amount column; skip opening/closing style headers."""
    exclude = ("opening", "closing", "received", "recieved", "balance", "uncleared")
    exact: str | None = None
    scored: list[tuple[int, str]] = []
    for c in df.columns:
        name = str(c).strip()
        low = name.lower()
        if not low or any(x in low for x in exclude):
            continue
        if low == "amount":
            exact = name
            break
        if "amount" in low:
            score = 3
            if any(x in low for x in ("paid", "spent", "expense", "debit")):
                score += 2
            scored.append((score, name))
    if exact is not None:
        return exact
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    return scored[0][1]


def nature_expense_category_summary(
    df: pd.DataFrame,
    *,
    category_column: str = "Category",
) -> tuple[pd.DataFrame, str | None]:
    """
    Group by final nature-of-expense (``Category``): row counts and optional sum of **Amount**.

    Returns ``(summary_table, amount_column_used_or_None)``. Last row is **— GRAND TOTAL —**.
    """
    if category_column not in df.columns:
        raise KeyError(f"Missing column {category_column!r}")
    amt_col = find_amount_column(df)
    cats = df[category_column].map(lambda x: "" if pd.isna(x) else str(x).strip())
    cats = cats.replace("", "(blank)")
    work = pd.DataFrame({"_cat": cats})
    if amt_col and amt_col in df.columns:
        raw_amt = df[amt_col].map(lambda x: str(x).strip().replace(",", "") if pd.notna(x) else "")
        work["_amt"] = pd.to_numeric(raw_amt, errors="coerce").fillna(0.0)
        g = work.groupby("_cat", dropna=False).agg(Rows=("_amt", "count"), Total_amount=("_amt", "sum")).reset_index()
        tot = float(g["Total_amount"].sum())
        if tot != 0.0:
            g["Pct_of_total"] = (g["Total_amount"] / tot * 100.0).round(1)
        else:
            g["Pct_of_total"] = 0.0
        special = g["_cat"].isin(["REVIEW", "(blank)"])
        g["_ord"] = special.astype(int)
        g = g.sort_values(["_ord", "Total_amount"], ascending=[True, False]).drop(columns="_ord")
        g = g.rename(columns={"_cat": "Nature of expense"})
        grand = pd.DataFrame(
            [
                {
                    "Nature of expense": "— GRAND TOTAL —",
                    "Rows": int(g["Rows"].sum()),
                    "Total_amount": float(g["Total_amount"].sum()),
                    "Pct_of_total": 100.0 if tot else 0.0,
                }
            ]
        )
        out = pd.concat([g, grand], ignore_index=True)
        return out, amt_col

    g = work.groupby("_cat", dropna=False).size().reset_index(name="Rows")
    g = g.rename(columns={"_cat": "Nature of expense"})
    g["Total_amount"] = pd.NA
    g["Pct_of_total"] = pd.NA
    g = g.sort_values("Rows", ascending=False).reset_index(drop=True)
    grand = pd.DataFrame(
        [
            {
                "Nature of expense": "— GRAND TOTAL —",
                "Rows": int(g["Rows"].sum()),
                "Total_amount": pd.NA,
                "Pct_of_total": pd.NA,
            }
        ]
    )
    out = pd.concat([g, grand], ignore_index=True)
    return out, None


def _cell_value_for_nature_export(value: str) -> str | None:
    """Blank cells for unknown / review so the sheet stays Tally-safe."""
    v = str(value).strip()
    if not v or v == REVIEW_TOKEN:
        return None
    return v


def _append_category_summary_excel(ws, start_row: int, summary: pd.DataFrame) -> None:
    """Write category totals block starting at ``start_row`` (1-based), columns A–D."""
    from openpyxl.styles import Font

    bold = Font(bold=True)
    r = start_row
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    t = ws.cell(row=r, column=1, value="Nature of expense — category totals")
    t.font = bold
    r += 1
    for col, title in enumerate(["Nature of expense", "Rows", "Total amount", "% of total"], start=1):
        c = ws.cell(row=r, column=col, value=title)
        c.font = bold
    r += 1
    for _, row in summary.iterrows():
        ws.cell(row=r, column=1, value=str(row["Nature of expense"]))
        ws.cell(row=r, column=2, value=int(row["Rows"]))
        ta = row.get("Total_amount")
        if ta is not None and pd.notna(ta):
            c3 = ws.cell(row=r, column=3, value=float(ta))
            c3.number_format = "#,##0.00"
        pt = row.get("Pct_of_total")
        if pt is not None and pd.notna(pt):
            c4 = ws.cell(row=r, column=4, value=float(pt) / 100.0)
            c4.number_format = "0.0%"
        r += 1


def fill_nature_of_expenses_column(
    file_bytes: bytes,
    parsed: ParsedSheet,
    nature_values: list[str],
    *,
    category_summary: pd.DataFrame | None = None,
) -> bytes:
    """
    Write nature-of-expense labels into the existing **Nature of expenses** column when present;
    otherwise append that column on the header row. Preamble and all other cells are preserved.

    If ``category_summary`` is given (from :func:`nature_expense_category_summary`), the same
    breakdown is appended below the data table (after one blank row).
    """
    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(file_bytes), data_only=False)
    ws = wb.active
    header_r = parsed.header_row_0based + 1
    max_c = ws.max_column or 1

    nature_col_idx = None
    for c in range(1, max_c + 2):
        val = ws.cell(row=header_r, column=c).value
        if val is not None and _header_matches_nature_of_expense(str(val)):
            nature_col_idx = c
            break

    if nature_col_idx is None:
        write_col = max_c + 1
        for c in range(1, max_c + 2):
            if ws.cell(row=header_r, column=c).value in (None, ""):
                write_col = c
                break
        ws.cell(row=header_r, column=write_col, value="Nature of expenses")
        nature_col_idx = write_col

    data = parsed.data.reset_index(drop=True)
    n = len(data)
    first_data_row = header_r + 1
    for i in range(n):
        r = first_data_row + i
        raw = nature_values[i] if i < len(nature_values) else ""
        ws.cell(row=r, column=nature_col_idx, value=_cell_value_for_nature_export(raw))

    if category_summary is not None and not category_summary.empty:
        if n <= 0:
            last_data_row = header_r
        else:
            last_data_row = first_data_row + n - 1
        summary_start = last_data_row + 2
        _append_category_summary_excel(ws, summary_start, category_summary)

    out = BytesIO()
    wb.save(out)
    out.seek(0)
    return out.read()
