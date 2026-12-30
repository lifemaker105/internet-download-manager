from datetime import datetime, time, timezone

import pytest

from core.models import DownloadRecord
from core.queue import DownloadQueue
from core.scheduler import Scheduler
from core.state import command_target, validate_transition
from engine import HostPolicy


def job(key, priority, host="a", deferred=0):
    return DownloadRecord(key, f"https://{host}/file", key, key + ".part", "", "",
                          priority=priority, not_before=deferred)


def test_priority_fifo_skip_blocked_host_and_enforce_both_caps():
    queue = DownloadQueue(max_active=3, per_host=1)
    jobs = [job("low", -1, "c"), job("normal", 0), job("first", 3),
            job("second", 3, "b"), job("future", 8, "d", 200)]

    def policy(host):
        return HostPolicy(host, 4)

    ready, wake = queue.select(jobs, {"other": "https://e:443"}, 100, policy)
    assert [j.id for j in ready] == ["first", "second"]
    assert wake == 200
    ready, _ = queue.select(jobs, {"other": "https://a:443"}, 100, policy)
    assert [j.id for j in ready] == ["second", "low"]


def test_schedule_inclusive_start_exclusive_end_and_overnight():
    day = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
    hour = 3600
    daytime = Scheduler((time(9), time(12)))
    assert daytime.next_start(day) == day + 9 * hour
    assert daytime.next_start(day, day + 12 * hour) == day + 33 * hour
    night = Scheduler((time(23), time(3)))
    assert night.next_start(day + 3 * hour) == day + 23 * hour
    assert night.next_start(day + hour) == day + hour
    assert night.next_start(day + 23 * hour) == day + 23 * hour


@pytest.mark.parametrize("old,new", [("queued", "completed"), ("downloading", "queued"),
                                      ("paused", "downloading"), ("failed", "completed"),
                                      ("completed", "queued"), ("cancelled", "downloading")])
def test_illegal_edges(old, new):
    with pytest.raises(ValueError):
        validate_transition(old, new)
    validate_transition("downloading", "queued", recovery=True)
    with pytest.raises(ValueError):
        command_target("failed", "resume")
