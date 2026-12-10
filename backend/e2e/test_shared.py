"""The generic post-deploy suite and the session fixtures it needs, re-exported so pytest collects them here."""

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
    expected_unavailable,
    pytest_generate_tests,
    route_coverage,
    route_probes,
    uncovered_routes,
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
    "expected_unavailable",
    "pytest_generate_tests",
    "route_coverage",
    "route_probes",
    "uncovered_routes",
]
