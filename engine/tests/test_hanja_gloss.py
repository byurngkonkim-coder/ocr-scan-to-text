"""한자 병기 R-23 — 독음이 맞는 짝만 살리고 고른다(2026-12-26, 공자의논어·인문학명강 실측)."""
import pytest

from core import hanja_gloss as hg, noise_rules as nr


@pytest.mark.parametrize("before, after", [
    ("이름은 이오 夷吾)로 공자보다", "이름은 이오(夷吾)로 공자보다"),
    ("‘무지몽매無知蒙昧하다는 의미", "‘무지몽매(無知蒙昧)하다는 의미"),
    ("牛羊우양 又從", "牛羊(우양) 又從"),
    ("제()나라의 대부", "제나라의 대부"),
    ("관포지교()로 알려진", "관포지교로 알려진"),
    ("역사歷史는 되풀이된다", "역사(歷史)는 되풀이된다"),          # 두음법칙
])
def test_tidy(before, after):
    assert hg.tidy(before) == (after, 1)


@pytest.mark.parametrize("keep", [
    "관중(管仲)은 관포지교(管鮑之交)로", "邦君이 爲兩君之好에 有反坫이어늘", "그 사람 人間 이야기",
    "學而時習之면 不亦說乎아", "함수 f(x)와 print() 를", "신문新刊 소식", "樊遲: 공자의 제자, 이름은 수(須)",
])
def test_tidy_keeps(keep):
    assert hg.tidy(keep) == (keep, 0)


def test_reading_checks():
    assert hg.is_pair("관포지교", "管鮑之交") and hg.reads("曰", "왈")
    assert not hg.is_pair("관중", "桓公") and not hg.is_pair("환공", "公")


@pytest.mark.parametrize("line", [
    "子貢: 공자의 수제자. 이름은 사(賜)이다.", "費宰:비읍의 수장. 계손씨 영지의 중심 도시.",
    "欲廉者욕렴자 필약절용자 牧之首務也목지수무야.",
])
def test_hanja_label_survives_noise_rules(line):
    assert nr.clean_page(line).startswith(line[:4])


def test_hanja_noise_is_still_dropped():
    assert nr.clean_page("臣麗因주기도문은 우리에게 주신 기도입니다") == "주기도문은 우리에게 주신 기도입니다"


def test_known_hanja_is_not_converted():
    assert hg.to_traditional("迹") == "迹"


def test_half_open_gloss_survives():
    assert hg.tidy(nr.clean_page("이름은 이오 夷吾)로공자보다 먼저 살았던 사람이다"))[0].startswith("이름은 이오(夷吾)로")


def test_name_split_by_spacing_is_rejoined():
    assert hg.tidy("환 공(桓公)을 도와")[0] == "환공(桓公)을 도와"
    assert hg.tidy("그 큰 공(桓公)을")[0] == "그 큰 공(桓公)을"


def test_stray_hanja_inside_known_word_is_dropped():
    from core.hanja_gloss import drop_stray
    book = "기술 혁신과 기술 개발, 새 기술 이야기. 공자가 말했다. "
    assert drop_stray(book + "센터에서 기舍술 혁신을") == book + "센터에서 기술 혁신을"
    for keep in ("공자가仁을 말했다", "군자가禮의 뜻을", "부모孝도", "기舍술"):
        assert drop_stray(keep) == keep
