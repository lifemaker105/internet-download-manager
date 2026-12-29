import pytest

from engine import RangeUnsupportedError, RemoteChangedError, RemoteIdentity
from engine.validator import if_range, verify_identity, verify_range


@pytest.mark.parametrize("value,error", [
    ("bytes 0-8/10", RemoteChangedError),
    ("bytes 1-9/10", RemoteChangedError),
    ("bytes 0-9/11", RemoteChangedError),
    ("bytes 0-9/*", RemoteChangedError),
    ("", RangeUnsupportedError),
])
def test_reject_wrong_window(value, error):
    with pytest.raises(error):
        verify_range(206, {"Content-Range": value}, 0, 10, 10)


def test_weak_etag_alone_cannot_resume():
    identity = RemoteIdentity("http://127.0.0.1", 10, 'W/"v1"', None, True)
    assert if_range(identity) is None
    with pytest.raises(RemoteChangedError):
        verify_identity(identity, identity)
