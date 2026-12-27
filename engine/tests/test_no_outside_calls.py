"""시험이 유료 API 를 부르거나 실제 기록 파일을 고치지 못하게 막는 장치(conftest.py)가 살아 있는가."""
import socket
from pathlib import Path

import pytest

from core import usage_tracker

ENGINE = Path(__file__).resolve().parent.parent


def test_outside_connection_is_blocked_and_recorded(outside_calls):
    with pytest.raises(OSError):
        socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=1)
    with socket.socket() as s, pytest.raises(OSError):
        s.connect(("203.0.113.1", 443))
    assert outside_calls == ["generativelanguage.googleapis.com", "203.0.113.1"]
    outside_calls.clear()                                       # 남아 있으면 이 시험이 실패한다


def test_connection_inside_this_pc_is_allowed(outside_calls):
    with socket.create_server(("127.0.0.1", 0)) as srv, socket.create_connection(srv.getsockname(), timeout=5):
        pass
    assert outside_calls == []


def test_usage_record_does_not_touch_the_real_file():
    real = ENGINE / "usage_stats.json"
    before = real.read_bytes() if real.exists() else None
    usage_tracker.record_vision(1, 6)
    assert (real.read_bytes() if real.exists() else None) == before
    assert usage_tracker._STATS_FILE.exists() and ENGINE not in usage_tracker._STATS_FILE.parents
