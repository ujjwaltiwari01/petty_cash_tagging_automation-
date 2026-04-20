# Petty cash tagging (Olive)

Streamlit app to classify Olive petty cash Excel lines into Tally **Nature of expenses** ledgers (Claude + optional keyword rules + memory), keep workbook layout, and append a category-wise total block to the export.

## Run locally

```bash
python -m venv .venv
.venv\Scripts\activate   # Windows
pip install -r requirements.txt
copy .env.example .env    # then set ANTHROPIC_API_KEY
streamlit run petty_cash_ai/app.py
```

## Streamlit Community Cloud

1. Connect this repo and set **Main file** to `petty_cash_ai/app.py`.
2. Add **`ANTHROPIC_API_KEY`** (and optionally `ANTHROPIC_MODEL`) in **App secrets** (TOML), not in the repo.
3. Optional: add `assets/olivelogo.png` in the repo if you want the header logo (gitignored patterns below exclude `.xlsx`/`.csv` data only).

## Environment

| Variable | Required | Notes |
|----------|----------|--------|
| `ANTHROPIC_API_KEY` | For Claude classification | Set in `.env` locally or Streamlit secrets |
| `ANTHROPIC_MODEL` | No | Defaults to `claude-sonnet-4-6` |
| `ANONYMIZE_DESCRIPTIONS` | No | `1` / `true` to mask digits before API |

## Repo layout

- `petty_cash_ai/app.py` — UI
- `petty_cash_ai/llm.py` — Anthropic tool calls
- `petty_cash_ai/classifier.py` — memory → heuristics → Claude
- `petty_cash_ai/categories.py` — allowed ledger names

Data files (`.xlsx`, `.csv`, large report folders, `.env`, `memory.json`) are excluded from git by `.gitignore`.
