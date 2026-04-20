from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from petty_cash_ai._env import load_dotenv_files
from petty_cash_ai.categories import LEDGER_CATEGORIES, REVIEW_TOKEN
from petty_cash_ai.heuristics import guess_ledger
from petty_cash_ai.llm import _anthropic_api_key, classify_expense_row, classify_restricted
from petty_cash_ai.memory_store import MemoryStore
from petty_cash_ai.utils import normalize_text

load_dotenv_files()


@dataclass
class ClassifyConfig:
    anthropic_model: str | None = None
    # (stage, row_index, row_total, detail) — e.g. stage "row", "claude", "fallback", "row_done"
    progress_hook: Callable[[str, int, int, str], None] | None = None


def _emit_progress(
    cfg: ClassifyConfig | None,
    stage: str,
    row_i: int,
    row_n: int,
    detail: str,
) -> None:
    if cfg and cfg.progress_hook:
        cfg.progress_hook(stage, row_i, row_n, detail)


def _canonicalize_to_ledger(pred: str, ledger: list[str]) -> str | None:
    pred = str(pred).strip()
    if pred in ledger:
        return pred
    lower_map = {x.lower(): x for x in ledger}
    return lower_map.get(pred.lower())


def _ledger_set(ledger: list[str]) -> set[str]:
    return set(ledger)


def _is_summary_description(description: str) -> bool:
    t = normalize_text(description)
    if not t:
        return False
    if t in ("total", "grand total", "sub total", "subtotal"):
        return True
    return t.startswith("total ") or " grand total" in f" {t} "


def _build_context_block(
    row: pd.Series,
    description_column: str,
    paid_to_column: str | None,
) -> str:
    lines: list[str] = []
    desc = row.get(description_column, "")
    lines.append(f"Expense description: {desc}")
    if paid_to_column and paid_to_column in row.index:
        lines.append(f"Paid to: {row.get(paid_to_column, '')}")

    skip = {
        description_column,
        paid_to_column,
        "Category",
        "Category_auto",
        "Needs_review",
        "Layer",
        "LLM_raw",
    }
    rest: list[tuple[str, str]] = []
    for k in row.index:
        ks = str(k).strip()
        if not ks or ks in skip:
            continue
        if "nature of expense" in ks.lower():
            continue
        v = row[k]
        if pd.isna(v) or str(v).strip() == "":
            continue
        rest.append((ks, str(v).strip()))
    for k, v in sorted(rest, key=lambda x: x[0].lower()):
        lines.append(f"{k}: {v}")
    return "\n".join(lines)


def classify_description(
    description: str,
    paid_to: str | None,
    context_block: str,
    *,
    memory: MemoryStore,
    ledger: list[str],
    cfg: ClassifyConfig | None = None,
    row_index: int | None = None,
    row_total: int | None = None,
) -> dict:
    cfg = cfg or ClassifyConfig()
    ri = int(row_index or 0)
    rn = int(row_total or 0)
    ledger_s = _ledger_set(ledger)
    raw_desc = str(description).strip()
    if raw_desc.lower() in ("nan", "none"):
        raw_desc = ""
    snippet = raw_desc[:72] + ("…" if len(raw_desc) > 72 else "")
    paid = str(paid_to).strip() if paid_to else None
    if paid and paid.lower() in ("nan", "none"):
        paid = None

    if not raw_desc:
        return {"Category_auto": "", "Layer": "empty", "LLM_raw": ""}

    if _is_summary_description(raw_desc):
        return {"Category_auto": REVIEW_TOKEN, "Layer": "summary-row", "LLM_raw": ""}

    mem_hit = memory.get(raw_desc, paid_to=paid)
    canon_mem = _canonicalize_to_ledger(mem_hit or "", ledger) if mem_hit else None
    if canon_mem and canon_mem in ledger_s:
        _emit_progress(cfg, "memory", ri, rn, f"From memory → {canon_mem}")
        return {"Category_auto": canon_mem, "Layer": "memory", "LLM_raw": ""}

    # Keyword rules first so obvious lines never depend on API / model deprecations.
    h0 = guess_ledger(raw_desc, paid, ledger_s)
    if h0:
        _emit_progress(cfg, "heuristic", ri, rn, f"Keyword rule → {h0}")
        return {"Category_auto": h0, "Layer": "heuristic", "LLM_raw": "heuristic"}

    api_key = _anthropic_api_key()
    llm_raw = ""
    picked: str | None = None

    def _claude_phase(msg: str) -> None:
        _emit_progress(cfg, "claude", ri, rn, msg)

    if not api_key:
        _emit_progress(cfg, "skip_api", ri, rn, "No API key — memory/heuristics only")

    if api_key:
        picked, llm_raw = classify_expense_row(
            context_block,
            ledger,
            model=cfg.anthropic_model,
            on_phase=_claude_phase,
        )
        if picked is None or picked not in ledger_s:
            _emit_progress(cfg, "fallback", ri, rn, "Structured pick unclear — text fallback…")
            fb = classify_restricted(
                context_block,
                ledger,
                model=cfg.anthropic_model,
                on_phase=_claude_phase,
            )
            llm_raw = f"{llm_raw}|fallback:{fb}"
            picked = _canonicalize_to_ledger(fb, ledger)
            if fb.strip().upper() == "UNKNOWN":
                picked = None

    if picked is None or picked not in ledger_s:
        h = guess_ledger(raw_desc, paid, ledger_s)
        if h:
            llm_raw = (llm_raw or "") + f"|heuristic:{h}"
            return {"Category_auto": h, "Layer": "heuristic", "LLM_raw": llm_raw}

    if picked is None or picked not in ledger_s:
        return {
            "Category_auto": REVIEW_TOKEN,
            "Layer": "claude" if api_key else "no-api-key",
            "LLM_raw": llm_raw,
        }

    return {"Category_auto": picked, "Layer": "claude", "LLM_raw": llm_raw}


def classify_dataframe(
    df: pd.DataFrame,
    description_column: str,
    *,
    paid_to_column: str | None = None,
    memory: MemoryStore,
    ledger: list[str] | None = None,
    cfg: ClassifyConfig | None = None,
    row_progress: Callable[[int, int, str], None] | None = None,
) -> pd.DataFrame:
    ledger = ledger or list(LEDGER_CATEGORIES)
    cfg = cfg or ClassifyConfig()
    out = df.copy()
    rows: list[dict] = []
    total = len(out)
    if total == 0:
        return out.reset_index(drop=True)
    if cfg.progress_hook:
        cfg.progress_hook("batch", 0, total, f"Starting — {total} row(s)")
    for i, (_, row) in enumerate(out.iterrows(), start=1):
        desc = row.get(description_column, "")
        paid = row.get(paid_to_column, "") if paid_to_column and paid_to_column in out.columns else None
        ctx = _build_context_block(row, description_column, paid_to_column)
        snippet = str(desc).strip()[:48] + ("…" if len(str(desc).strip()) > 48 else "")
        if row_progress:
            row_progress(i, total, snippet or "—")
        if cfg.progress_hook:
            cfg.progress_hook("start", i, total, snippet or "—")
        res = classify_description(
            str(desc),
            str(paid) if paid is not None and str(paid).strip() else None,
            ctx,
            memory=memory,
            ledger=ledger,
            cfg=cfg,
            row_index=i,
            row_total=total,
        )
        rows.append(res)
        if cfg.progress_hook:
            lyr = str(res.get("Layer", ""))
            cat = str(res.get("Category_auto", ""))[:40]
            cfg.progress_hook("done", i, total, f"{lyr} → {cat}")
    meta = pd.DataFrame(rows)
    merged = pd.concat([out.reset_index(drop=True), meta], axis=1)
    merged["Category"] = merged["Category_auto"]
    merged["Needs_review"] = merged["Category_auto"] == REVIEW_TOKEN
    return merged


def apply_memory_updates_from_corrections(
    df: pd.DataFrame,
    *,
    description_column: str,
    paid_to_column: str | None,
    memory: MemoryStore,
    ledger: list[str] | None = None,
) -> int:
    ledger = ledger or list(LEDGER_CATEGORIES)
    ledger_s = _ledger_set(ledger)
    updates: list[tuple[str, str, str | None]] = []
    for _, row in df.iterrows():
        desc = str(row.get(description_column, "")).strip()
        auto = str(row.get("Category_auto", "")).strip()
        final = str(row.get("Category", "")).strip()
        paid: str | None = None
        if paid_to_column and paid_to_column in df.columns:
            p = str(row.get(paid_to_column, "")).strip()
            paid = p or None
        if not desc or final not in ledger_s:
            continue
        if normalize_text(final) == normalize_text(auto):
            continue
        updates.append((desc, final, paid))
    if not updates:
        return 0
    memory.update_many(updates)
    return len(updates)
