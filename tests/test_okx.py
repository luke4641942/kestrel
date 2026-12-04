"""OKX public data (kestrel.data.okx), against a fake OKX: candles walked back in pages,
only confirmed days kept, the funding archive listed and parsed, storage and revisions."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import polars as pl
import pytest

from kestrel.data import okx

DAY = 86_400_000
START = datetime(2024, 1, 1, tzinfo=UTC)


def ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def candle(t: datetime, close: float, confirmed: str = "1") -> list[str]:
    return [str(ms(t)), "1", str(close + 1), "0.5", str(close), "9", "9", "9", confirmed]


def archive(rates: list[tuple[datetime, float]]) -> bytes:
    rows = "\n".join(f"BTC-USDT-SWAP,{r},{ms(t)}" for t, r in rates)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "instrument_name,funding_rate,funding_time\n" + rows + "\n")
    return buf.getvalue()


def fake(days: int = 250, unconfirmed_last: bool = True) -> httpx.Client:
    all_candles = [
        candle(
            START + timedelta(days=k), 100 + k, "0" if unconfirmed_last and k == days - 1 else "1"
        )
        for k in range(days)
    ][::-1]  # newest first, as OKX sends them
    month = datetime(2024, 2, 1, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v5/market/history-candles":
            after = int(request.url.params["after"])
            page = [c for c in all_candles if int(c[0]) < after][:100]
            return httpx.Response(200, json={"code": "0", "data": page})
        if request.url.path == "/api/v5/public/market-data-history":
            # dateTs is midnight UTC+8 (the previous day in UTC), as OKX sends it; the
            # month must come from the file's name.
            file = {
                "dateTs": str(ms(month - timedelta(hours=8))),
                "filename": "BTC-USDT-SWAP-fundingrates-2024-02.zip",
                "url": "https://static.okx.com/f.zip",
            }
            detail = {"groupDetails": [file]}
            return httpx.Response(200, json={"code": "0", "data": [{"details": [detail]}]})
        if request.url.path == "/f.zip":
            return httpx.Response(
                200, content=archive([(month, 0.0001), (month + timedelta(hours=8), -0.0002)])
            )
        return httpx.Response(404)

    return httpx.Client(base_url=okx.BASE, transport=httpx.MockTransport(handler))


def test_candles_walk_back_in_pages_and_keep_only_closed_days() -> None:
    got = okx.daily_candles(fake(), "BTC-USDT", START, START + timedelta(days=400), lambda _: None)
    assert got.height == 249  # 250 days, the newest not yet closed
    assert got["open_time"].is_sorted()
    assert got["open_time"][0] == START
    assert got["close"][0] == pytest.approx(100.0)


def test_candles_respect_the_window() -> None:
    lo, hi = START + timedelta(days=10), START + timedelta(days=20)
    got = okx.daily_candles(fake(), "BTC-USDT", lo, hi, lambda _: None)
    assert got["open_time"].min() == lo
    assert got["open_time"].max() == hi - timedelta(days=1)


def test_the_funding_archive_is_listed_and_parsed() -> None:
    got = okx.funding(
        fake(), "BTC-USDT", datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 3, 1, tzinfo=UTC),
        lambda _: None,
    )  # fmt: skip
    assert got.height == 2
    assert got["rate"].to_list() == [0.0001, -0.0002]
    assert got["time"][0] == datetime(2024, 2, 1, tzinfo=UTC)


def test_an_error_code_is_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "50011", "msg": "Too Many Requests"})

    http = httpx.Client(base_url=okx.BASE, transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="Too Many Requests"):
        okx.daily_candles(http, "BTC-USDT", START, START + timedelta(days=5), lambda _: None)


def test_months_span_the_range() -> None:
    got = okx.months(datetime(2024, 11, 15, tzinfo=UTC), datetime(2025, 2, 1, tzinfo=UTC))
    assert [m.strftime("%Y-%m") for m in got] == ["2024-11", "2024-12", "2025-01", "2025-02"]


def test_storage_reports_a_revision(tmp_path: Path) -> None:
    frame = pl.DataFrame(
        {"time": [START], "rate": [0.0001]},
        schema=okx.FUNDING_SCHEMA,  # type: ignore[arg-type]
    )
    assert okx.save(tmp_path, "funding", "BTC-USDT-SWAP", frame) is None
    revised = frame.with_columns(rate=pl.lit(0.0002))
    assert "1 stored rows revised" in str(okx.save(tmp_path, "funding", "BTC-USDT-SWAP", revised))
    loaded = okx.load(tmp_path, "funding", "BTC-USDT-SWAP")
    assert loaded is not None
    assert loaded["rate"][0] == pytest.approx(0.0002)
    assert okx.load(tmp_path, "candles", "nothing") is None
