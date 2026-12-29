import asyncio

import pytest

from engine import SegmentPool, SegmentSnapshot, initial_segments


async def test_split_excludes_outstanding_read_and_preserves_checkpoint():
    pool = SegmentPool(initial_segments(200, 2))
    assert await pool.claim() == (0, 0)
    assert await pool.claim() == (1, 100)
    assert await pool.reserve(0, 80) == (0, 80)
    assert await pool.reserve(1, 20) == (100, 120)
    # Largest unclaimed suffix is [120,200). Concurrent thieves get disjoint halves.
    assert await asyncio.gather(pool.claim(), pool.claim()) == [(2, 160), (3, 140)]
    assert await pool.end(1) == 140
    assert await pool.end(3) == 160
    await pool.commit(1, 100, 12)
    await pool.abort_reservation(1)
    assert await pool.reserve(1, 100) == (112, 140)
    assert (await pool.snapshots())[1].durable_end == 100
    await pool.mark_durable()
    assert (await pool.snapshots())[1].durable_end == 112


@pytest.mark.parametrize("second_start", [9, 11])
def test_reject_overlapping_or_incomplete_map(second_start):
    with pytest.raises(ValueError, match="contiguous"):
        SegmentPool([SegmentSnapshot(0, 0, 10, 0),
                     SegmentSnapshot(1, second_start, 20, second_start)])
