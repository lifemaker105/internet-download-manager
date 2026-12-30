"""Share one live connection budget per origin across all HTTP jobs."""
from engine import HostLimiter, HostPolicy

from .repository import Repository


class HostPolicyStore:
    def __init__(self, repository: Repository, max_connections: int = 8):
        if max_connections < 1:
            raise ValueError("Invalid host connection budget")
        self.repository = repository
        self.cap = max_connections
        self._limiters: dict[str, HostLimiter] = {}

    async def load(self) -> None:
        self._limiters = {
            p.host: HostLimiter(p, cap=self.cap) for p in await self.repository.host_policies()
        }

    def limiter(self, host: str) -> HostLimiter:
        if host not in self._limiters:
            self._limiters[host] = HostLimiter(HostPolicy(host, self.cap), cap=self.cap)
        return self._limiters[host]

    async def save(self, policy: HostPolicy) -> None:
        await self.repository.save_host_policy(policy)
