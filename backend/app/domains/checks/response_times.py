"""Response times as a fixed-bucket histogram, so percentiles merge without raw samples.

A histogram counts samples into buckets named by their inclusive upper bound in
milliseconds. Counts add, so a check costs one counter increment and any set of histograms
sums to the histogram of all their samples. A percentile is interpolated linearly within the
bucket it falls in, so it is an estimate no further off than that bucket is wide.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from typing import Final

BUCKET_BOUNDS_MS: Final = (50, 100, 150, 200, 300, 400, 500, 750, 1000, 1500, 2000, 3000, 5000, 10_000, 30_000)
"""Each bucket's inclusive upper bound; the last also takes every slower sample."""


def bucket_bound(latency_ms: float) -> int:
    """Return the upper bound of the bucket a response time falls in.

    Args:
        latency_ms: The response time in milliseconds.

    Returns:
        The bucket's bound, the last one for anything slower than every bound.
    """
    index = bisect_left(BUCKET_BOUNDS_MS, latency_ms)
    return BUCKET_BOUNDS_MS[min(index, len(BUCKET_BOUNDS_MS) - 1)]


@dataclass(frozen=True, slots=True)
class ResponseTimeHistogram:
    """How many response times fell in each bucket.

    Attributes:
        counts: The samples per bucket, in the order of `BUCKET_BOUNDS_MS`.
    """

    counts: tuple[int, ...] = (0,) * len(BUCKET_BOUNDS_MS)

    def __post_init__(self) -> None:
        """Refuse counts that do not describe the buckets.

        Raises:
            ValueError: When there is not one non-negative count per bucket.
        """
        if len(self.counts) != len(BUCKET_BOUNDS_MS) or min(self.counts) < 0:
            msg = f"invalid histogram counts: {self.counts}"
            raise ValueError(msg)

    @property
    def samples(self) -> int:
        """Return how many response times were counted.

        Returns:
            The number of samples.
        """
        return sum(self.counts)

    def percentile(self, percent: int) -> float | None:
        """Estimate a percentile by interpolating within the bucket it falls in.

        Args:
            percent: Which percentile, from 1 to 100.

        Returns:
            The response time in milliseconds to one decimal, or None without samples.

        Raises:
            ValueError: When `percent` is out of range.
        """
        if not 1 <= percent <= 100:  # noqa: PLR2004
            msg = f"percent must be from 1 to 100, got {percent}"
            raise ValueError(msg)
        rank = self.samples * percent / 100
        below = 0
        lower = 0
        for bound, count in zip(BUCKET_BOUNDS_MS, self.counts, strict=True):
            if count and below + count >= rank:
                return round(lower + (bound - lower) * (rank - below) / count, 1)
            below += count
            lower = bound
        return None
