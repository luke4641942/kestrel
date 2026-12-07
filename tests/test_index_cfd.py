"""Index CFD 5-minute candles (kestrel.data.index_cfd, P7)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import fx, index_cfd
from tests.test_month_end_fix import candle

HOLDOUT = datetime(2025, 1, 1, tzinfo=UTC)


def server(times: list[datetime], calls: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        since = datetime.fromisoformat(request.url.params["from"].replace("Z", "+00:00"))
        count = int(request.url.params["count"])
        page = [t for t in times if t >= since][:count]
        if request.url.params["includeFirst"] == "false":
            page = page[1:]  # OANDA leaves out a later page's first candle
        return httpx.Response(200, json={"candles": [candle(t) for t in page]})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_the_fetch_pages_through_and_stops_before_the_holdout(tmp_path: Path) -> None:
    start = HOLDOUT - timedelta(minutes=5 * 12_000)
    times = [start + timedelta(minutes=5 * k) for k in range(12_010)]  # 10 past the holdout
    calls: list[httpx.Request] = []
    frame = index_cfd.fetch("NAS100_USD", server(times, calls), "token", HOLDOUT, start=start)
    assert calls[0].url.path.endswith("/instruments/NAS100_USD/candles")
    assert calls[0].url.params["granularity"] == "M5"
    assert "token" not in str(calls[0].url)
    assert frame.height == 12_000
    assert frame["open_time"].max() == HOLDOUT - timedelta(minutes=5)
    assert index_cfd.problems(frame, HOLDOUT) == []
    index_cfd.save(frame, tmp_path, "NAS100_USD", HOLDOUT)
    assert index_cfd.load(tmp_path, "NAS100_USD", HOLDOUT).height == 12_000


def test_a_server_error_is_retried_and_a_client_error_is_not() -> None:
    start = HOLDOUT - timedelta(minutes=15)
    times = [start + timedelta(minutes=5 * k) for k in range(3)]
    replies = iter([504, 502, 200])
    waits: list[float] = []

    honest = server(times, [])

    def flaky(request: httpx.Request) -> httpx.Response:
        code = next(replies, 200)
        if code != 200:
            return httpx.Response(code, text="gateway timeout")
        return honest.get(str(request.url))

    got = index_cfd.fetch("NAS100_USD", httpx.Client(transport=httpx.MockTransport(flaky)),
                          "token", HOLDOUT, start=start, sleep=waits.append)  # fmt: skip
    assert got.height == 3
    assert waits == [2.0, 4.0]

    def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="bad token")

    with pytest.raises(fx.FxError, match="HTTP 401"):
        index_cfd.fetch("NAS100_USD", httpx.Client(transport=httpx.MockTransport(denied)),
                        "token", HOLDOUT, start=start, sleep=waits.append)  # fmt: skip
    assert waits == [2.0, 4.0]


def frame_at(times: list[datetime]) -> pl.DataFrame:
    return fx.parse([candle(t) for t in times])


def test_integrity_errors_are_reported_and_block_the_save(tmp_path: Path) -> None:
    t0 = datetime(2010, 3, 1, 15, tzinfo=UTC)
    dup = frame_at([t0, t0])
    off = frame_at([t0 + timedelta(minutes=3)])
    late = frame_at([HOLDOUT])
    crossed = frame_at([t0]).with_columns(pl.lit(2.0).alias("bid_close"))
    assert "duplicate candles" in index_cfd.problems(dup, HOLDOUT)
    assert "stamps off the 5-minute grid" in index_cfd.problems(off, HOLDOUT)
    assert "candles inside the index holdout" in index_cfd.problems(late, HOLDOUT)
    assert "crossed close quotes" in index_cfd.problems(crossed, HOLDOUT)
    with pytest.raises(fx.FxError, match="not saved"):
        index_cfd.save(dup, tmp_path, "NAS100_USD", HOLDOUT)
    assert not index_cfd.path(tmp_path, "NAS100_USD").exists()


def test_a_stored_file_reaching_the_holdout_is_refused(tmp_path: Path) -> None:
    target = index_cfd.path(tmp_path, "SPX500_USD")
    target.parent.mkdir(parents=True)
    frame_at([HOLDOUT]).write_parquet(target)
    with pytest.raises(fx.FxError, match="holdout"):
        index_cfd.load(tmp_path, "SPX500_USD", HOLDOUT)


def session(day: datetime, skip: int = 0) -> list[datetime]:
    start, _ = index_cfd.session_span(day)
    return [start + timedelta(minutes=5 * k) for k in range(index_cfd.SESSION_CANDLES - skip)]


def test_the_session_follows_new_york_daylight_saving() -> None:
    winter, _ = index_cfd.session_span(datetime(2010, 1, 15, tzinfo=UTC))
    summer, end = index_cfd.session_span(datetime(2010, 7, 15, tzinfo=UTC))
    assert winter == datetime(2010, 1, 15, 14, 30, tzinfo=UTC)
    assert summer == datetime(2010, 7, 15, 13, 30, tzinfo=UTC)
    assert end == datetime(2010, 7, 15, 20, 0, tzinfo=UTC)


def test_coverage_counts_complete_sessions_and_missing_candles() -> None:
    winter = session(datetime(2010, 1, 15, tzinfo=UTC))
    summer = session(datetime(2010, 7, 15, tzinfo=UTC), skip=3)
    night = [datetime(2010, 7, 15, 2, tzinfo=UTC)]  # outside the session: not counted
    saturday = session(datetime(2010, 7, 17, tzinfo=UTC))  # a weekend: not counted
    cov = index_cfd.coverage(frame_at(sorted(winter + summer + night + saturday)))
    assert len(cov) == 1
    y = cov[0]
    assert (y.year, y.weekdays, y.complete, y.missing) == (2010, 2, 1, 3)


def test_the_ingest_needs_the_index_section_and_a_token(tmp_path: Path) -> None:
    bare = tmp_path / "bare.toml"
    repo = Path(__file__).resolve().parents[1] / "kestrel.toml"
    text = repo.read_text()
    bare.write_text(text[: text.index("[indices]")])
    got = CliRunner().invoke(
        app, ["ingest-indices", "--data-dir", str(tmp_path), "--config", str(bare)]
    )
    assert got.exit_code == 1
    assert "[indices]" in got.output
    got = CliRunner(env={"KESTREL_OANDA_TOKEN": ""}).invoke(
        app, ["ingest-indices", "--data-dir", str(tmp_path), "--config", str(repo)]
    )
    assert got.exit_code == 1
    assert "KESTREL_OANDA_TOKEN" in got.output
