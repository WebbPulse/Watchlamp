"""The generic post-deploy suite, re-exported so pytest collects it here.

The session fixtures the groups need come from `webbpulse.e2e.suite_fixtures`, which the
`webbpulse.e2e` plugin registers.
"""

from webbpulse.e2e.suite import (
    TestAccessLogHealth,
    TestBrowser,
    TestCoverage,
    TestFrontend,
    TestHygiene,
    TestIdentity,
    TestReachability,
    TestRouteCoverage,
    TestRouteCut,
    pytest_generate_tests,
)

__all__ = [
    "TestAccessLogHealth",
    "TestBrowser",
    "TestCoverage",
    "TestFrontend",
    "TestHygiene",
    "TestIdentity",
    "TestReachability",
    "TestRouteCoverage",
    "TestRouteCut",
    "pytest_generate_tests",
]
