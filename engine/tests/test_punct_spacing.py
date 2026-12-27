"""부호·의존명사 '수' 둘레 띄어쓰기(R-19) — 원본 PDF 와 결과 60권을 견줘 나온 꼴(2026-12-26)."""
import re

import pytest

from core import spacing
from core.korean_corrector import refine_korean_text
from core.punct_spacing import fix_punct_spacing

needs_kiwi = pytest.mark.skipif(not spacing.is_available(), reason="kiwipiepy 없음")


@needs_kiwi
@pytest.mark.parametrize("src, want", [
    ('그가 말했다."가진 자원이 없다."라고', '그가 말했다. "가진 자원이 없다."라고'),
    ('"어서 오세요."드디어 왔다.', '"어서 오세요." 드디어 왔다.'),
    ('"직업은 뭐죠?"나보고 묻는다면', '"직업은 뭐죠?" 나보고 묻는다면'),
    ("'인기 있고 싶다'는욕망이", "'인기 있고 싶다'는 욕망이"),
    ("박사님의<신뢰할 수 있는>을", "박사님의 <신뢰할 수 있는>을"),
    ("쓴<여행일기>속에", "쓴 <여행일기> 속에"),
    ("(HMR)시장이 커졌다", "(HMR) 시장이 커졌다"),
    ("(웃음)싸울", "(웃음) 싸울"),
    ("될 수있다", "될 수 있다"),
    ("잃을 수도있다", "잃을 수도 있다"),
    ("셀 수없이 많은", "셀 수 없이 많은"),
    ("이르기까지 의 과정", "이르기까지의 과정"),
])
def test_spaced(src, want):
    assert fix_punct_spacing(src)[0] == want
    assert fix_punct_spacing(want) == (want, 0)      # 두 번 돌려도 같다


@needs_kiwi
@pytest.mark.parametrize("keep", [
    '"없어요."라고 말했다.', "비(非)정규직과 신(新)제품", "(주)삼성은", "비(non)대면", "이(Lee)박사는", "(데이터)화 되었다", "(ESG)형 투자",
    "포터(Porter)는", "미(고수익 사업)였던 중국", "실수없이 했다", "수없이 많은", "별수없이", "변수없이", "점수도있다",
    "a<b이고 c>d인", "대통령(노무현)때", "3(세)대", "그는 24\"모니터를 \"샀다\"고",
    '말했다."하나만 있는 따옴표',                      # 짝이 안 맞는 줄은 손대지 않는다
    "# 1장 '나'라는존재", "| '나'라는존재 | 표 |",      # 제목·표
    "이르기까지 의사가 되려는",
])
def test_kept(keep):
    assert fix_punct_spacing(keep) == (keep, 0)


@needs_kiwi
def test_letters_never_change():
    s = '그가"아니다."하고(웃음)말했다.<책>을읽을 수있다. \'나\'는누구'
    assert re.sub(r"\s", "", fix_punct_spacing(s)[0]) == re.sub(r"\s", "", s)
