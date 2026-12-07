"""Every validation study, kept so its looks count as trials.

A robustness check or a walk-forward tries many parameter settings on data that has been
seen. None of them is saved as a run, but each is still a look, and the deflated Sharpe
(kestrel.validation.deflated) must count it. So every study is saved here with the
Sharpe of each setting it tried:

    <data>/validation/<study id>.json

Studies are written atomically and never edited, like runs.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from kestrel.atomic import write_atomically


@dataclass(frozen=True)
class Look:
    """One parameter setting a study tried, and the annual Sharpe it showed."""

    params: dict[str, int]
    sharpe: float | None


@dataclass(frozen=True)
class Study:
    kind: Literal[
        "robustness",
        "walk-forward",
        "random-entry",
        "random-timing",
        "confirmation",
        "short-study",
        "dealer-gamma",
        "gamma-rank",
        "forward-record",
    ]
    strategy: str
    symbol: str
    interval: str
    start: str
    end: str
    looks: list[Look]
    verdict: str
    detail: dict[str, Any] = field(default_factory=dict)
    """What the report showed: per-setting results, folds, ratios."""
    confirmation: bool = False
    """A confirmation run of the exploration experiment: counted in its own trial pool."""
    market: str | None = None
    """The market whose pool its looks count in (kestrel.validation.deflated.pool_of):
    ``"indices"`` or ``"forex"``; None is crypto's main pool."""


class ValidationLog:
    def __init__(self, data_dir: Path | str) -> None:
        self.root = Path(data_dir) / "validation"
        self._cache: dict[Path, tuple[int, int, dict[str, Any]]] = {}

    def save(self, study: Study) -> str:
        created = datetime.now(UTC)
        study_id = f"{created:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        self.root.mkdir(parents=True, exist_ok=True)
        doc = {"id": study_id, "created_at": created.isoformat(), **asdict(study)}
        write_atomically(
            self.root / f"{study_id}.json",
            lambda tmp: tmp.write_text(json.dumps(doc, indent=2, default=str)),
        )
        return study_id

    def studies(self) -> list[dict[str, Any]]:
        """Saved studies, newest first. Each file is read again only when it changes
        (``_cache``: path -> (mtime, size, study)); treat them as read-only."""
        found = []
        for p in self.root.glob("*.json"):
            st = p.stat()
            hit = self._cache.get(p)
            if hit is None or hit[:2] != (st.st_mtime_ns, st.st_size):
                hit = (st.st_mtime_ns, st.st_size, json.loads(p.read_text()))
                self._cache[p] = hit
            found.append(hit[2])
        return sorted(found, key=lambda s: s["created_at"], reverse=True)
