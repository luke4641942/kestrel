"""Volatility forecasters: GARCH(1,1), EWMA and the rolling window, and how they're scored."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kestrel import volatility as vol


def simulate(model: vol.Garch, n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    r = np.empty(n)
    s2 = model.long_run_variance
    for t in range(n):
        r[t] = math.sqrt(s2) * rng.standard_normal()
        s2 = model.omega + model.alpha * r[t] ** 2 + model.beta * s2
    return r


TRUE = vol.Garch(omega=2e-5 * (1 - 0.95), alpha=0.10, beta=0.85)


def test_fit_recovers_a_known_garch() -> None:
    r = simulate(TRUE, 6000, seed=1)
    fitted = vol.fit_garch(r - r.mean())
    assert fitted.alpha == pytest.approx(0.10, abs=0.03)
    assert fitted.beta == pytest.approx(0.85, abs=0.04)
    assert 0 < fitted.persistence < 1


def test_a_warm_start_lands_in_the_same_place() -> None:
    r = simulate(TRUE, 3000, seed=2)
    cold = vol.fit_garch(r)
    warm = vol.fit_garch(r, start=vol.Garch(1e-6, 0.2, 0.7))
    assert warm.alpha == pytest.approx(cold.alpha, abs=0.01)
    assert warm.beta == pytest.approx(cold.beta, abs=0.01)


def test_too_little_data_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 100"):
        vol.fit_garch(np.zeros(50))


def test_variances_follow_the_recursion_by_hand() -> None:
    m = vol.Garch(omega=0.1, alpha=0.2, beta=0.5)
    s2 = vol.garch_variances(m, np.array([1.0, -2.0]), start=1.0)
    assert s2.tolist() == pytest.approx([1.0, 0.1 + 0.2 + 0.5, 0.1 + 0.8 + 0.5 * 0.8])


def test_no_lookahead_variances_and_estimators_ignore_later_returns() -> None:
    r = simulate(TRUE, 400, seed=3)
    changed = r.copy()
    changed[300:] = 10 * np.random.default_rng(9).standard_normal(100)
    s_full = vol.garch_variances(TRUE, r, 1e-4)
    s_changed = vol.garch_variances(TRUE, changed, 1e-4)
    assert np.array_equal(s_full[:301], s_changed[:301])  # variance for day 300 reads r[:300]
    for f in (lambda x: vol.rolling_variance(x, 30), vol.ewma_variance):
        a, b = f(r), f(changed)
        assert np.array_equal(a[:300], b[:300], equal_nan=True)


def test_multi_day_forecast_starts_at_tomorrow_and_reverts_to_the_long_run() -> None:
    m = vol.Garch(omega=0.05, alpha=0.1, beta=0.85)  # long run 1.0
    assert vol.garch_mean_variance(m, 4.0, 1) == pytest.approx(4.0)
    assert vol.garch_mean_variance(m, 4.0, 2) == pytest.approx((4.0 + 1 + 0.95 * 3) / 2)
    assert vol.garch_mean_variance(m, 4.0, 100_000) == pytest.approx(1.0, abs=1e-3)


def test_rolling_and_ewma_by_hand() -> None:
    r = np.array([1.0, -1.0, 3.0, 0.0])
    rv = vol.rolling_variance(r, 3)
    assert math.isnan(rv[1])
    assert rv[2] == pytest.approx(np.var([1.0, -1.0, 3.0], ddof=1))
    e = vol.ewma_variance(r, lam=0.5, warmup=2)
    assert math.isnan(e[0])
    assert e[1] == pytest.approx(1.0)
    assert e[2] == pytest.approx(0.5 * 1.0 + 0.5 * 9.0)


def test_realised_variance_is_the_days_after() -> None:
    r = np.array([5.0, 1.0, 2.0, 3.0])
    rv = vol.realised_variance(r, 2)
    assert rv[0] == pytest.approx((1 + 4) / 2)
    assert rv[1] == pytest.approx((4 + 9) / 2)
    assert np.isnan(rv[2:]).all()


def test_qlike_is_zero_when_exact_and_punishes_under_forecasting_more() -> None:
    assert vol.qlike(np.array([2.0]), np.array([2.0]))[0] == pytest.approx(0.0)
    under = vol.qlike(np.array([2.0]), np.array([1.0]))[0]
    over = vol.qlike(np.array([2.0]), np.array([4.0]))[0]
    assert under > over > 0


def test_newey_west_t() -> None:
    rng = np.random.default_rng(4)
    zero_mean = rng.standard_normal(5000)
    assert abs(vol.newey_west_t(zero_mean, 5)) < 3
    shifted = zero_mean + 0.5
    assert vol.newey_west_t(shifted, 5) > 10
    # Overlapping sums of iid noise are autocorrelated: plain SE overstates t, NW corrects it.
    overlapped = np.convolve(rng.standard_normal(5030) + 0.02, np.ones(30), mode="valid")
    assert abs(vol.newey_west_t(overlapped, 29)) < abs(vol.newey_west_t(overlapped, 0))
    with pytest.raises(ValueError, match="at least two"):
        vol.newey_west_t(np.array([1.0]), 1)
