"""Does Binance's 5 USDT minimum distort the basket results? (note
does-the-5-usdt-minimum-distort-the-basket). A disclosed study, run once.

Each pair is a saved run of a strategy and the comparison it was judged against (a saved
control run, or BTC held: the run's own benchmark). Both are re-run with today's code and
config at the run's own starting cash and at 5,000 USDT, same settings and period, unsaved.
Costs are percentages, so the only thing the account size changes is which orders fall under
the minimum. Not trials: no setting changes, and nothing is saved.

Per pair: each side's Sharpe and refused orders at both sizes, and whether the strategy beats
its comparison on Sharpe at each size. A verdict "changes" if that answer differs between the
two sizes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

BIG = Decimal(5000)
BTC_HELD = "BTC held"


@dataclass(frozen=True)
class Pair:
    label: str
    run: str
    against: str
    """A saved control run's id, or BTC_HELD (the strategy run's own benchmark)."""
    against_label: str


PAIRS = (
    Pair(
        "trend-basket, top 10",
        "20261113-075500-c11ec7",
        "20261113-075717-a565e2",
        "large-basket top 10",
    ),
    Pair(
        "high-anchor, 3 of 20",
        "20261113-075805-71f073",
        "20261113-075811-402ccb",
        "large-basket top 20",
    ),
    Pair(
        "low-vol-3, 3 of 20",
        "20261129-121549-a1b369",
        "20261129-121602-0419d8",
        "large-basket top 20",
    ),
    Pair("xs-momentum, top 3", "20261114-235637-ce853c", BTC_HELD, BTC_HELD),
    Pair("eth-btc-value", "20261115-011538-163d56", "20261115-011539-980ba7", "btc-eth-half"),
    Pair(
        "vol-continuation-15", "20261203-124050-e9919a", "20261203-124051-b38ed1", "own-15-basket"
    ),
    Pair(
        "btc-rotation-8 (G1, pursued)",
        "20261116-020010-6efe56",
        "20261126-112935-549f7d",
        "own-8-basket",
    ),
    Pair("trend-trio (watch)", "20261115-064934-41cba0", "20261115-064934-239951", "trio-hold"),
)
"""Fixed before any re-run: every saved basket run whose orders were refused for the
minimum, with its comparison, plus G1 and trend-trio (the pursued and watched baskets)."""


@dataclass(frozen=True)
class Side:
    sharpe: float
    refused: int
    trades: int


@dataclass(frozen=True)
class Row:
    pair: Pair
    cash: Decimal
    small: tuple[Side, Side]
    """(strategy, comparison) at the run's own cash."""
    big: tuple[Side, Side]
    """(strategy, comparison) at BIG."""

    @property
    def beats_small(self) -> bool:
        return self.small[0].sharpe > self.small[1].sharpe

    @property
    def beats_big(self) -> bool:
        return self.big[0].sharpe > self.big[1].sharpe

    @property
    def changes(self) -> bool:
        return self.beats_small != self.beats_big


Runner = Callable[[str, str, Decimal], tuple[Side, Side, Decimal]]
"""(run id, comparison, cash or 0 for the run's own) -> (strategy, comparison, cash used)."""


def run(rerun: Runner) -> list[Row]:
    rows = []
    for p in PAIRS:
        a, b, cash = rerun(p.run, p.against, Decimal(0))
        c, d, _ = rerun(p.run, p.against, BIG)
        rows.append(Row(p, cash, (a, b), (c, d)))
    return rows


def format_result(rows: list[Row]) -> str:
    def cell(s: Side) -> str:
        return f"{s.sharpe:5.2f} ({s.refused:3} refused of {s.trades + s.refused:4})"

    lines = [
        "The 5 USDT minimum  ·  each pair re-run at its own cash and at 5,000 USDT, today's code",
        "",
        f"  {'pair':30} {'cash':>5}  {'strategy':>27}  {'comparison':>27}  beats",
    ]
    for r in rows:
        for label, cash, (s, c), beats in (
            (r.pair.label, str(int(r.cash)), r.small, r.beats_small),
            ("", str(int(BIG)), r.big, r.beats_big),
        ):
            lines.append(f"  {label:30} {cash:>5}  {cell(s):>27}  {cell(c):>27}  "
                         f"{'yes' if beats else 'no'}")  # fmt: skip
    changed = [r.pair.label for r in rows if r.changes]
    lines += [
        "",
        f"  Comparisons: {'; '.join(f'{r.pair.label} vs {r.pair.against_label}' for r in rows)}",
        "",
        f"  Verdicts that change with the account size: {len(changed)} of {len(rows)}"
        + (f" ({', '.join(changed)})" if changed else ""),
    ]
    return "\n".join(lines)
