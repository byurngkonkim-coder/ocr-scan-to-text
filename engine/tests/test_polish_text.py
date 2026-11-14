"""text_cleaner.polish_text — 안티그래비티 enhance_reprocessed_md.py 에서 고른 규칙(2026-11-14).

재처리본 430권에 규칙마다 따로 대어 표본을 본 뒤 오작동이 없던 것만 넣었다.
KEEP 은 같은 측정에서 원래 규칙이 망가뜨린 정상 문장이다 — 규칙을 넓히면 여기서 걸린다.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import text_cleaner

FIX = {
    # 빠진 마침표 — 문장 끝 '-다' 뒤 접속어·새 주어 (OCR 이 마침표를 못 읽음, 735곳)
    "생각했기 때문이다 사실 이 격언은": "생각했기 때문이다. 사실 이 격언은",
    "낫기 때문이다 따라서 노조가": "낫기 때문이다. 따라서 노조가",
    "불안해져 의심한다 그러나 죽은 자는": "불안해져 의심한다. 그러나 죽은 자는",
    "우는 그의 자이다그는 초나라": "우는 그의 자이다. 그는 초나라",
    # 'ㄹ 수' 뒤 있다·없다 띄우기 (약 4,400곳)
    "위협할 수있었다.": "위협할 수 있었다.",
    "참을 수없을 정도로": "참을 수 없을 정도로",
    "가질 수있을까?": "가질 수 있을까?",
    # '-시켜야 하다' 띄우기
    "핀으로 고정시켜야했다.": "핀으로 고정시켜야 했다.",
    "발전시키고자한다면": "발전시키고자 한다면",
    # 깨진 책 제목 괄호
    "이때 완성된 책이 바로<손자병법)이다.": "이때 완성된 책이 바로〈손자병법〉이다.",
    "Janet Abbate, <Inventing the Internet), 2000": "Janet Abbate, 〈Inventing the Internet〉, 2000",
    "조루비노가 쓴 {석세스 코드 45)라는 책": "조루비노가 쓴 《석세스 코드 45》라는 책",
    "이러한「손자병법>」의 본질": "이러한「손자병법」의 본질",
}

KEEP = [
    # 원래 규칙의 오작동 — '수밖에' 는 한 낱말, '잘하다'·'뽐내다' 류는 건드리지 않는다
    "복귀할 수밖에 없었다", "그 수없는 날들", "요리를 잘한다", "말을 잘하는 사람",
    # 닫는 따옴표·조사 앞은 띄우지 않는다
    '"영포가 반란을 일으킨 것은 당연합니다."', "'발전'에 대한 믿음", "'무엇을'은 전략이다",
    # 쉼표 뒤 숫자·문장 끝 숫자는 그대로(2등급·5차 협상)
    "1등급 객사는 ‘대사’,2등급 객사는", "절충안이 마련되기 시작했다5 차협상 때",
    # 괄호 안에 괄호가 또 있거나 짝이 섞이면 그대로
    "대하소설 {백록원(白鹿)중에", "자이 {1Q84» BOOK1(신초샤, 2009)에", "「하지만<대비>」에 대해서",
    "<표 3-1>과 같다", "<그림 (a))",
    # 제목 줄은 손대지 않는다
    "# 생각했기 때문이다 사실",
    # 문장이 이어지는 '-다고'
    "그렇다고 했다고 한다",
]


@pytest.mark.parametrize("src, want", FIX.items())
def test_fixes(src, want):
    assert text_cleaner.polish_text(src)[0] == want


@pytest.mark.parametrize("text", KEEP)
def test_keeps(text):
    assert text_cleaner.polish_text(text)[0] == text


def test_counts_changes():
    out, n = text_cleaner.polish_text("때문이다 사실 그렇다. 할 수있다.")
    assert out == "때문이다. 사실 그렇다. 할 수 있다." and n == 2


def test_rebuild_applies_polish():
    from core import remake_md
    _, body, _ = remake_md.rebuild("본문은 이렇다. 우리가 바꿀 수있는 것은 적다고 생각한다 그러나 시도한다.\n")
    assert "수 있는" in body and "생각한다. 그러나" in body
