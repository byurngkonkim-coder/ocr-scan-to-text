"""tests 공통 — 04_처리엔진 을 import 경로에 올린다.

파일마다 sys.path.insert 를 두면 빠진 파일이 수집 순서에 따라 조용히 깨진다
(test_anthropic_response_guard.py 가 가장 먼저 수집되며 `No module named 'core'`).
"""
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"       # 화면을 만들 때마다 api.gradio.app 에 버전을 묻는다

import pytest  # noqa: E402

_LOCAL = ("127.0.0.1", "::1", "localhost", "0.0.0.0", "", "None")


@pytest.fixture(autouse=True)
def outside_calls(monkeypatch):
    """시험은 이 PC 밖으로 나가지 않는다 — API 키가 있는 PC 에서 실제로 과금됐다(2026-12-27 Gemini 1회).
    막기만 하면 엔진이 예외를 삼키고 다른 길로 가 시험이 통과하므로, 나가려 한 것 자체를 실패로 본다."""
    tried = []
    connect, connect_ex, getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def check(host):
        host = host.decode() if isinstance(host, bytes) else str(host)
        if host not in _LOCAL:
            tried.append(host)
            raise OSError(f"시험에서 바깥 연결을 막음: {host}")

    def guarded(real):
        def call(self, address):
            if isinstance(address, tuple):
                check(address[0])
            return real(self, address)
        return call

    def lookup(host, *a, **k):
        check(host)
        return getaddrinfo(host, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", guarded(connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guarded(connect_ex))
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    yield tried
    if tried:
        pytest.fail(f"시험이 바깥으로 연결하려 했습니다: {sorted(set(tried))} — 가짜 응답을 쓰거나 local=True 로 부르세요")


@pytest.fixture(autouse=True)
def _usage_stats_in_temp(monkeypatch, tmp_path_factory):
    """가짜 응답을 쓰는 시험이 실제 요금 기록(usage_stats.json)에 호출 수를 더했다."""
    from core import usage_tracker
    monkeypatch.setattr(usage_tracker, "_STATS_FILE", tmp_path_factory.getbasetemp() / "usage_stats.json")


@pytest.fixture(autouse=True)
def _no_proofread(monkeypatch):
    """대조 교정은 윈도우 문자 인식을 띄워 쪽을 한 번 더 읽는다 — 쓰는 시험(test_proofread_*)만 켠다."""
    from core import config
    monkeypatch.setattr(config, "get_proofread", lambda: False)


@pytest.fixture(autouse=True)
def _no_layout_model(monkeypatch):
    """배치 감지 모델은 있는 PC 와 없는 PC 가 있다 — 시험은 없는 것으로 하고, 쓰는 시험만 켠다."""
    from core import layout_detect
    monkeypatch.setattr(layout_detect, "available", lambda: False)
