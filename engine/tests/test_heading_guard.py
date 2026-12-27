"""차례 제목 표시가 바로 앞 문장의 끝줄을 지우지 않는다(이너게임, 2026-12-27)."""
from core import text_cleaner as tc

NL = chr(10)
BODY = "다소간의 자기부정과 실패에 대한 불안감 등이 성과를 크게 훼손하기 때문"
NEXT = "이너게임의 목표는 자신의 잠재역량을 발휘하는 데 방해가 되는 내적인 요소를 억제하는 것이다."


def _mark(lines, title):
    return tc.mark_headings([NL.join(lines)], [{"level": 2, "title": title, "page": None}], [], {})[0]


def test_short_sentence_end_before_title_is_kept():
    for end in ("이다.", "없다.", "기회다.", "업문화다."):
        got = _mark([BODY, end, "이너게임과아우터게임", NEXT], "이너게임과 아우터게임")
        assert end in got.split(NL) and "## 이너게임과 아우터게임" in got


def test_two_line_title_ending_with_period_is_still_one_title():
    got = _mark([BODY + "이다.", "보이지 않는 세계를", "보는 눈이 있다.", NEXT], "보이지 않는 세계를 보는 눈이 있다.")
    assert "## 보이지 않는 세계를 보는 눈이 있다." in got and got.count("보는 눈이") == 1


def test_guard_text_never_leaks():
    got = tc.mark_headings([NL.join([BODY, "이다.", NEXT])], [{"level": 1, "title": "없는 제목", "page": None}], [], {})[0]
    assert got == NL.join([BODY, "이다.", NEXT])


def test_question_title_read_a_little_differently_is_still_title():
    # 프로직장인궁금재무제표분석 — 차례와 본문의 글자가 조금 다르다
    got = _mark(["재무비율은 회사의 상태를 한눈에 보여 주는 숫자이며 다음 장에서", "손익계산서를 보먼 무엇을 알수 있나요?", NEXT],
                "손익계산서를 보면 무엇을 알 수 있나요")
    assert "## 손익계산서를 보면 무엇을 알 수 있나요" in got
