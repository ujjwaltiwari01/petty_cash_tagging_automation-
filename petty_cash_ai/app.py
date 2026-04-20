from __future__ import annotations

import base64
import os
import sys
from io import BytesIO
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from petty_cash_ai._env import load_dotenv_files

load_dotenv_files()

import pandas as pd
import streamlit as st

from petty_cash_ai.categories import LEDGER_CATEGORIES, REVIEW_TOKEN
from petty_cash_ai.classifier import (
    ClassifyConfig,
    apply_memory_updates_from_corrections,
    classify_dataframe,
)
from petty_cash_ai.llm import _anthropic_api_key
from petty_cash_ai.memory_store import MemoryStore
from petty_cash_ai.utils import (
    fill_nature_of_expenses_column,
    load_petty_cash_excel,
    nature_expense_category_summary,
)

LOGO_PATH = _ROOT / "assets" / "olivelogo.png"

st.set_page_config(page_title="Petty cash — Olive", layout="wide")


def _render_header() -> None:
    """Logo left + title on one row, vertically centered (flex), theme-aware text."""
    title = "Petty cash tagging"
    if LOGO_PATH.is_file():
        raw = LOGO_PATH.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        st.markdown(
            f"""
<style>
  .pc-header {{
    display: flex;
    flex-direction: row;
    align-items: center;
    justify-content: flex-start;
    gap: 1.25rem;
    margin: 0 0 0.35rem 0;
    padding: 0;
  }}
  .pc-header img {{
    width: 156px;
    height: auto;
    display: block;
    margin: 0;
    padding: 0;
    flex-shrink: 0;
    object-fit: contain;
  }}
  .pc-header .pc-title {{
    margin: 0;
    padding: 0;
    font-size: clamp(1.75rem, 4vw, 2.75rem);
    font-weight: 700;
    line-height: 1.12;
    letter-spacing: -0.02em;
    color: var(--text-color, inherit);
    border: none;
  }}
</style>
<div class="pc-header">
  <img src="data:image/png;base64,{b64}" alt="Olive by Embassy" />
  <div class="pc-title">{title}</div>
</div>
""",
            unsafe_allow_html=True,
        )
    else:
        st.title(title)
        st.caption("Add **assets/olivelogo.png** for the Olive logo.")


def _memory() -> MemoryStore:
    if "_memory_store" not in st.session_state:
        st.session_state["_memory_store"] = MemoryStore()
    return st.session_state["_memory_store"]


def _reset_workflow() -> None:
    for k in ("file_bytes", "raw_df", "parsed", "classified_df", "source_name", "_upload_sig"):
        st.session_state.pop(k, None)


mem = _memory()

_render_header()
st.markdown(
    "Upload your **Olive** petty cash sheet. We fill **Nature of expenses** only — layout stays the same. "
    "For **Tally-ready 100%**, every row must end as a real ledger (use the editor for any **REVIEW** rows before download)."
)

f = st.file_uploader("Excel file (.xlsx)", type=["xlsx"])
if f is not None:
    data = f.getvalue()
    sig = (f.name, len(data))
    if st.session_state.get("_upload_sig") != sig:
        try:
            raw_df, parsed = load_petty_cash_excel(BytesIO(data))
            st.session_state["file_bytes"] = data
            st.session_state["raw_df"] = raw_df
            st.session_state["parsed"] = parsed
            st.session_state["source_name"] = f.name
            st.session_state["_upload_sig"] = sig
            st.session_state.pop("classified_df", None)
            st.success(f"Loaded **{f.name}** (header row {parsed.header_row_0based + 1}).")
        except Exception as e:
            st.error(str(e))
            _reset_workflow()

if st.session_state.get("parsed"):
    parsed = st.session_state["parsed"]
    payee_hint = f" Payee column: **{parsed.paid_to_column}**." if parsed.paid_to_column else " No payee column detected."
    st.caption(
        f"Description column: **{parsed.description_column}**.{payee_hint} "
        "Output is written to **Nature of expenses** (same sheet shape)."
    )

    with st.expander("Preview first rows", expanded=False):
        st.dataframe(parsed.data.head(12), use_container_width=True)

    with st.expander("Settings", expanded=False):
        if not _anthropic_api_key():
            st.warning(
                "Set **ANTHROPIC_API_KEY** in `.env` for Claude. Without it, only **memory** + **keyword heuristics** apply."
            )
        model = st.text_input(
            "Claude model",
            value=os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6"),
        )

    if st.button("Run classification", type="primary"):
        cfg = ClassifyConfig(anthropic_model=model or None)
        progress_bar = st.progress(0.0)
        status_line = st.empty()

        def _progress_hook(stage: str, row_i: int, row_n: int, detail: str) -> None:
            if row_n <= 0:
                return
            detail_s = (detail or "").replace("\n", " ")
            if len(detail_s) > 140:
                detail_s = detail_s[:137] + "…"
            if stage == "batch":
                frac = 0.0
            elif stage == "start":
                frac = max(0.0, (row_i - 1) / row_n)
            elif stage == "done":
                frac = row_i / row_n
            elif stage in ("memory", "heuristic"):
                frac = max(0.0, (row_i - 1) / row_n) + 0.12 / row_n
            elif stage == "skip_api":
                frac = max(0.0, (row_i - 1) / row_n) + 0.2 / row_n
            elif stage == "fallback":
                frac = max(0.0, (row_i - 1) / row_n) + 0.55 / row_n
            elif stage == "claude":
                frac = max(0.0, (row_i - 1) / row_n) + 0.35 / row_n
            else:
                frac = max(0.0, (row_i - 0.5) / row_n)
            progress_bar.progress(min(1.0, frac))
            status_line.markdown(
                f"**{stage}** · row **{row_i}** / **{row_n}** — {detail_s}"
            )

        cfg.progress_hook = _progress_hook
        df_out = classify_dataframe(
            parsed.data,
            parsed.description_column,
            paid_to_column=parsed.paid_to_column,
            memory=mem,
            ledger=list(LEDGER_CATEGORIES),
            cfg=cfg,
        )
        progress_bar.progress(1.0)
        status_line.success(f"Done — **{len(df_out)}** row(s) tagged.")
        st.session_state["classified_df"] = df_out

    if st.session_state.get("classified_df") is not None:
        full = st.session_state["classified_df"]
        st.subheader("Nature of expense")
        n_rows = len(full)
        n_review = int((full["Category_auto"] == REVIEW_TOKEN).sum()) if "Category_auto" in full.columns else 0
        n_ok = n_rows - n_review
        c1, c2, c3 = st.columns(3)
        c1.metric("Rows tagged", n_rows)
        c2.metric("Ready ledger pick", n_ok, help="Suggested or resolved to a real Tally ledger")
        c3.metric("Needs your review", n_review, help="Set Nature of expense to a ledger for Tally-ready 100%")
        st.caption(
            "Adjust any row below, then download. **REVIEW** rows export with that token until you pick a ledger — "
            "clear them for a fully Tally-ready file."
        )

        desc_col = parsed.description_column
        paid_col = parsed.paid_to_column
        show_cols = [c for c in (desc_col, paid_col, "Category_auto", "Category") if c and c in full.columns]
        view = full[show_cols].copy()
        view = view.rename(columns={"Category_auto": "Suggested", "Category": "Nature of expense"})

        options = list(LEDGER_CATEGORIES) + [REVIEW_TOKEN]
        edited = st.data_editor(
            view,
            column_config={
                desc_col: st.column_config.TextColumn("Expense description", disabled=True),
                **(
                    {
                        paid_col: st.column_config.TextColumn("Paid to", disabled=True),
                    }
                    if paid_col
                    else {}
                ),
                "Suggested": st.column_config.TextColumn("Suggested", disabled=True),
                "Nature of expense": st.column_config.SelectboxColumn(
                    "Nature of expense",
                    options=options,
                    required=True,
                ),
            },
            disabled=[c for c in view.columns if c != "Nature of expense"],
            hide_index=True,
            use_container_width=True,
            num_rows="fixed",
            key="nature_editor",
        )

        for idx in edited.index:
            if idx in full.index:
                full.at[idx, "Category"] = edited.at[idx, "Nature of expense"]
        st.session_state["classified_df"] = full

        remember = st.checkbox("Save my picks to memory for next time", value=True)

        summary_df = None
        amt_src = None
        try:
            summary_df, amt_src = nature_expense_category_summary(full, category_column="Category")
        except Exception as ex:
            st.warning(f"Could not build category totals: {ex}")

        name = st.session_state.get("source_name", "petty_cash.xlsx")
        nature_series = full["Category"].astype(str).tolist()
        xlsx_out = fill_nature_of_expenses_column(
            st.session_state["file_bytes"],
            parsed,
            nature_values=nature_series,
            category_summary=summary_df,
        )

        if remember:
            n = apply_memory_updates_from_corrections(
                full,
                description_column=parsed.description_column,
                paid_to_column=parsed.paid_to_column,
                memory=mem,
                ledger=list(LEDGER_CATEGORIES),
            )
            if n:
                st.caption(f"Saved **{n}** new mapping(s) to memory.")

        st.download_button(
            label="Download Excel (same layout, Nature of expenses filled)",
            data=xlsx_out,
            file_name=name.replace(".xlsx", "_tagged.xlsx"),
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        st.divider()
        st.subheader("Nature of expense — category-wise totals")
        st.caption("The same table is appended at the **bottom of the downloaded Excel** (columns A–D).")
        if summary_df is not None and not summary_df.empty:
            if amt_src:
                disp = summary_df.rename(
                    columns={
                        "Total_amount": "Total amount",
                        "Pct_of_total": "% of total",
                    }
                )
                st.caption(
                    f"Totals sum column **{amt_src}** by the **Nature of expense** value in the editor (**Category**). "
                    "Adjust rows above to refresh this breakdown."
                )
                col_cfg = {
                    "Nature of expense": st.column_config.TextColumn("Nature of expense"),
                    "Rows": st.column_config.NumberColumn("Rows", format="%d"),
                    "Total amount": st.column_config.NumberColumn(
                        "Total amount",
                        format="%.2f",
                        help="Sum of line amounts in this category",
                    ),
                    "% of total": st.column_config.NumberColumn(
                        "% of total",
                        format="%.1f",
                        help="Share of summed amounts (last row = 100%)",
                    ),
                }
            else:
                disp = summary_df[["Nature of expense", "Rows"]].copy()
                st.caption(
                    "No **Amount** column detected on this sheet — row counts by category only."
                )
                col_cfg = {
                    "Nature of expense": st.column_config.TextColumn("Nature of expense"),
                    "Rows": st.column_config.NumberColumn("Rows", format="%d"),
                }
            st.dataframe(
                disp,
                hide_index=True,
                use_container_width=True,
                column_config=col_cfg,
            )

with st.expander("Allowed ledgers (Tally)", expanded=False):
    st.dataframe(pd.DataFrame({"Ledger": LEDGER_CATEGORIES}), hide_index=True, height=min(400, 28 * len(LEDGER_CATEGORIES)))

st.caption("API: `.env` → **ANTHROPIC_API_KEY**. Optional: **ANONYMIZE_DESCRIPTIONS=1**.")
