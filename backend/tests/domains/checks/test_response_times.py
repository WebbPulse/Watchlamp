"""Percentile math over the fixed response-time buckets."""

from __future__ import annotations

import pytest

from app.domains.checks.response_times import BUCKET_BOUNDS_MS, ResponseTimeHistogram, bucket_bound


def histogram(counts: dict[int, int]) -> ResponseTimeHistogram:
    """Build a histogram from its non-empty buckets.

    Args:
        counts: The samples by bucket bound.

    Returns:
        The histogram.
    """
    return ResponseTimeHistogram(tuple(counts.get(bound, 0) for bound in BUCKET_BOUNDS_MS))


@pytest.mark.parametrize(
    ("latency_ms", "bound"), [(0.0, 50), (50.0, 50), (50.1, 100), (250.0, 300), (30_000.0, 30_000), (45_000.0, 30_000)]
)
def test_a_response_time_falls_in_the_first_bucket_that_holds_it(latency_ms: float, bound: int) -> None:
    """Bounds are inclusive, and the last bucket takes everything slower."""
    assert bucket_bound(latency_ms) == bound


@pytest.mark.parametrize(
    ("counts", "p50", "p95"),
    [
        ({50: 100}, 25.0, 47.5),
        ({50: 50, 100: 50}, 50.0, 95.0),
        ({200: 90, 1000: 10}, 177.8, 875.0),
        ({300: 1}, 250.0, 295.0),
        ({30_000: 2}, 20_000.0, 29_000.0),
    ],
)
def test_percentiles_interpolate_within_their_bucket(counts: dict[int, int], p50: float, p95: float) -> None:
    """A percentile sits as far into its bucket as its rank does."""
    found = histogram(counts)

    assert (found.percentile(50), found.percentile(95)) == (p50, p95)


def test_no_samples_have_no_percentile() -> None:
    """An empty histogram answers None rather than zero."""
    assert ResponseTimeHistogram().percentile(50) is None


@pytest.mark.parametrize("percent", [0, 101])
def test_an_impossible_percentile_is_refused(percent: int) -> None:
    """Only 1 to 100 name a percentile."""
    with pytest.raises(ValueError, match="percent"):
        histogram({50: 1}).percentile(percent)


@pytest.mark.parametrize("counts", [(1,), (-1, *([0] * (len(BUCKET_BOUNDS_MS) - 1)))])
def test_counts_must_describe_the_buckets(counts: tuple[int, ...]) -> None:
    """A histogram needs one non-negative count per bucket."""
    with pytest.raises(ValueError, match="invalid histogram"):
        ResponseTimeHistogram(counts)
