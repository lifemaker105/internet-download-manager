"""Admission windows use UTC, with an inclusive start and exclusive end."""
from datetime import datetime, time, timedelta, timezone


class Scheduler:
    def __init__(self, window: tuple[time, time] | None = None):
        self.window = window

    def next_start(self, now: float, not_before: float = 0) -> float:
        candidate = max(now, not_before)
        if self.window is None:
            return candidate
        start, end = self.window
        day = datetime.fromtimestamp(candidate, timezone.utc)
        clock = day.time()
        if start == end:
            return candidate
        if start < end:
            if start <= clock < end:
                return candidate
            if clock >= end:
                day += timedelta(days=1)
        elif clock >= start or clock < end:  # Across midnight.
            return candidate
        return datetime.combine(day.date(), start, timezone.utc).timestamp()
