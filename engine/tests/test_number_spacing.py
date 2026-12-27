"""숫자와 글자 사이 띄어쓰기 R-21 — 결과 61권에서 따온 예."""
import pytest

from core import number_spacing as ns


@pytest.mark.parametrize("src,want", [
    ("20분 동안 웃으면3분간 격렬하게", "20분 동안 웃으면 3분간 격렬하게"),
    ("하루2번씩1주일을 해 보라", "하루 2번씩 1주일을 해 보라"),
    ("전 세계60개국2,300명", "전 세계 60개국 2,300명"),
    ("약5년간에 걸쳐", "약 5년간에 걸쳐"),
    ("오전9시에 11월5일", "오전 9시에 11월 5일"),
    ("이제500번 이상을", "이제 500번 이상을"),
    ("향후2~3년이", "향후 2~3년이"),
    ("독감으로 2주동안 앓았다", "독감으로 2주 동안 앓았다"),
    ("5분안에 3년이상 10년전에 4살때", "5분 안에 3년 이상 10년 전에 4살 때"),
    ("3분의2이상은", "3분의 2 이상은"),
    ("3년만에 돌아왔다", "3년 만에 돌아왔다"),
    ("진정한 사과의5가지 비결", "진정한 사과의 5가지 비결"),
])
def test_space_inserted(src, want):
    assert ns.fix_number_spacing(src)[0] == want


@pytest.mark.parametrize("keep", [
    "제1부와 제2차 세계대전", "코로나19로 닫았다", "코로나19 이후 3년간", "아이폰6를 샀다", "예제0", "그림14근무자 성과평가",
    "1930년대에 태어난 50대이다", "3명이 상을 받았다", "2시간 40분짜리 영화", "10만에 이르는", "3년 전쟁", "5년 후반기",
    "3년중반", "1인당 2만원", "3분간 21세기의", "아이폰6시리즈", "3일이 전부다", "2,000만대 이하",
    "## 하루2번씩", "| 하루2번 |", "[p.317]",
])
def test_kept_as_is(keep):
    assert ns.fix_number_spacing(keep) == (keep, 0)


def test_percent_followed_by_noun_or_josa():
    if not ns.spacing.is_available():
        pytest.skip("Kiwi 없음")
    assert ns.fix_number_spacing("2010년 이후 91%증가")[0] == "2010년 이후 91% 증가"
    assert ns.fix_number_spacing("30%가 30%의 30%로")[0] == "30%가 30%의 30%로"


def test_only_spaces_change():
    src = "보고서는4시면다될 것이고 2주동안5분안에 91%증가했다. 영업이익61억원"
    assert ns.fix_number_spacing(src)[0].replace(" ", "") == src.replace(" ", "")


@pytest.mark.parametrize("keep", ["가설11. 시장이 다르다", "4월 14일제13-529호", "성공한다 사려4 회장은", "문장3회의"])
def test_footnotes_and_document_numbers_kept(keep):
    assert ns.fix_number_spacing(keep) == (keep, 0)


def test_titles_get_same_number_spacing():
    from core import toc_ebook
    want = {"01자본주의사회": "01 자본주의사회", "1예상하지 못한": "1 예상하지 못한", "5가지 비결": "5가지 비결",
            "1인 기업": "1인 기업", "4차산업혁명": "4차산업혁명", "3의 법칙": "3의 법칙"}
    entries = [{"title": t} for t in want]
    toc_ebook.tidy_titles(entries)
    assert [e["title"] for e in entries] == list(want.values())
