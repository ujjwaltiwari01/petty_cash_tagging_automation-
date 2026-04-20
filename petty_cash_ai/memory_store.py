from __future__ import annotations

import json
from pathlib import Path

from petty_cash_ai.utils import compound_memory_key, normalize_text


def default_memory_path() -> Path:
    return Path(__file__).resolve().parent / "memory.json"


class MemoryStore:
    """Exact lookup: normalized description (optionally with payee) -> ledger category."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_memory_path()
        self._data: dict[str, str] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self._data = {}
            return
        with open(self.path, encoding="utf-8") as f:
            raw = json.load(f)
        self._data = {normalize_text(k): str(v).strip() for k, v in raw.items()}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2, sort_keys=True)

    def get(self, description: str, paid_to: str | None = None) -> str | None:
        p = str(paid_to).strip() if paid_to else ""
        compound = compound_memory_key(description, p or None)
        if compound in self._data:
            return self._data[compound]
        # Backward compatibility: keys stored as description-only
        return self._data.get(normalize_text(description))

    def set(self, description: str, category: str, paid_to: str | None = None) -> None:
        p = str(paid_to).strip() if paid_to else ""
        key = compound_memory_key(description, p or None)
        self._data[key] = category.strip()

    def update_many(self, triples: list[tuple[str, str, str | None]]) -> None:
        for desc, cat, paid in triples:
            self.set(desc, cat, paid)
        self.save()
