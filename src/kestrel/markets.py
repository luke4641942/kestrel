"""Which market a strategy, note, decision or run belongs to (Luke, 2026-11-23).

Kestrel researches more than one market, each with its own data, engine, holdout and
trial pool: crypto (Binance spot), forex (P6), index CFDs (P7, 2026-12-07) and, parked,
futures. The market is read from the implementation's key, so no file has to say it
twice: ``fx:`` keys and studies run by ``kestrel fx-study`` (their command in
``research.STUDIES``) trade forex; ``ix:`` keys and studies run by ``kestrel ix-study``
trade index CFDs; everything else (strategies and studies) trades crypto. Binance's
EURUSDT and PAXGUSDT are crypto here: they were traded on Binance, through the crypto
engine.
"""

from __future__ import annotations

from typing import Literal

from kestrel.research import STUDIES

AssetClass = Literal["crypto", "forex", "indices", "futures"]
ASSET_CLASSES: tuple[AssetClass, ...] = ("crypto", "forex", "indices", "futures")
POOL_OF_CLASS: dict[AssetClass, str] = {
    "crypto": "main",
    "forex": "forex",
    "indices": "indices",
    "futures": "futures",
}
"""The trial pool each market's results are judged against (kestrel.validation.deflated)."""


def asset_class(implementation: str | None) -> AssetClass:
    """The market an implementation trades; a draft with none yet is crypto's default."""
    if implementation and implementation.startswith("fx:"):
        return "forex"
    if implementation and STUDIES.get(implementation, "").startswith("kestrel fx-study "):
        return "forex"
    if implementation and implementation.startswith("ix:"):
        return "indices"
    if implementation and STUDIES.get(implementation, "").startswith("kestrel ix-study "):
        return "indices"
    return "crypto"
