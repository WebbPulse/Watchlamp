"""Test doubles for the checks domain: a scripted resolver."""

from __future__ import annotations

from ipaddress import ip_address
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.domains.checks.ssrf import IPAddress


class FakeResolver:
    """A resolver that answers from a script, one answer per lookup, and counts calls."""

    def __init__(self, answers: Mapping[str, Sequence[Sequence[str]]]) -> None:
        """Script the answers for each hostname.

        Args:
            answers: Per hostname, the answer for each successive lookup; the
                last answer repeats once the script runs out.
        """
        self._answers = {host: [[ip_address(a) for a in answer] for answer in seq] for host, seq in answers.items()}
        self.calls: list[str] = []

    async def __call__(self, host: str, port: int) -> list[IPAddress]:
        """Answer a lookup from the script.

        Args:
            host: The hostname looked up.
            port: The destination port, unused.

        Returns:
            The scripted addresses for this lookup.

        Raises:
            OSError: When the hostname has no scripted answer.
        """
        del port
        if host not in self._answers:
            msg = f"no such host {host}"
            raise OSError(msg)
        answers = self._answers[host]
        index = min(self.calls.count(host), len(answers) - 1)
        self.calls.append(host)
        return answers[index]
