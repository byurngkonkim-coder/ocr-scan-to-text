"""형태소 분석이 줄 끝 밖의 자리를 돌려줘도 멈추지 않는다(하이퍼포머, 2026-12-27)."""
from types import SimpleNamespace as T

from core import spacing


def test_token_past_line_end_is_ignored(monkeypatch):
    line = "실적은 어떠"
    toks = [T(start=0, len=2, tag="NNG"), T(start=2, len=1, tag="JX"), T(start=4, len=2, tag="VA"),
            T(start=len(line), len=0, tag="EF")]
    monkeypatch.setattr(spacing, "_get", lambda: T(tokenize=lambda _: toks))
    assert spacing._word_joints(line) == {2, 3}
