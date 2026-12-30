"""Select runnable jobs without letting a blocked host stall the entire queue."""
from collections import Counter
from collections.abc import Callable, Sequence

from engine import HostPolicy

from .models import DownloadRecord
from .scheduler import Scheduler


class DownloadQueue:
    def __init__(self, max_active: int = 3, per_host: int = 2, scheduler: Scheduler | None = None):
        if min(max_active, per_host) < 1:
            raise ValueError("Queue limits must be positive")
        self.max_active = max_active
        self.per_host = per_host
        self.scheduler = scheduler or Scheduler()

    def select(self, queued: Sequence[DownloadRecord], active: dict[str, str], now: float,
               policy: Callable[[str], HostPolicy]) -> tuple[list[DownloadRecord], float | None]:
        """Return admissions and next timed wakeup. Active maps job IDs to origins."""
        counts = Counter(active.values())
        ready = []
        wake = None
        for job in sorted(queued, key=lambda j: -j.priority):
            if len(active) + len(ready) >= self.max_active:
                break
            host = job.host
            limits = policy(host)
            if job.id in active or counts[host] >= min(self.per_host, limits.max_connections):
                continue
            when = self.scheduler.next_start(now, max(job.not_before, limits.cooldown_until))
            if when > now:
                wake = min(wake, when) if wake is not None else when
                continue
            ready.append(job)
            counts[host] += 1
        return ready, wake
