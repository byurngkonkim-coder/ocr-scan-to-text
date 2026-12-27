"""깨진 머리글 제거가 본문을 지우지 않는다 — 행복잠언3000 317쪽('악처였습니다.사람들이' 소실, 2026-12-26)."""
from core import noise_rules as nr

NL = chr(10)
_WORDS = ["바다", "하늘", "나무", "구름", "바람", "햇살", "기차", "편지", "저녁", "아침", "겨울", "연필"]


def _pages(end):
    """쪽마다 본문이 다르고 가장자리 줄에 같은 흔한 말이 되풀이되는 짧은 쪽들."""
    return [NL.join([f"{w} 이야기", f"{w}처럼 {end(w)} {w}를 바라보며", f"가운데 줄에는 {w}만 있다", f"{w}에서 끝난다"])
            for w in _WORDS]


def test_common_polite_ending_is_body():
    pages = _pages(lambda w: "살아가고 있었습니다.그렇습니다.사람들은")
    assert nr.strip_fuzzy_headers(pages)[0] == pages


def test_imperative_ending_is_body():
    pages = _pages(lambda w: "된다는 사실을 기억합시다")
    assert nr.strip_fuzzy_headers(pages)[0] == pages


def test_lone_span_unlike_others_is_body():
    cuts = {(1, 0): "실리콘밸리 천재들의 생각", (2, 0): "실리콘벨리 천재들의 생각", (3, 0): "실리콘밸리 천재듣의 생각",
            (9, 1): "그러나 노자의 무위자연의"}
    assert nr._body_cuts(cuts) == {(9, 1)}


def test_garbled_running_header_still_removed():
    heads = ["실리콘밸리 천재들의 생각아포리즘", "실리콘벨리 천재들의 생각아포리즘", "실리콘밸리 천재들의 생각아포리줌"]
    pages = [NL.join([f"{heads[i % 3]} {20 + i}", f"{w}에 대한 본문이 길게 이어진다", f"가운데 {w}", f"{w} 끝줄"])
             for i, w in enumerate(_WORDS)]
    out, n = nr.strip_fuzzy_headers(pages)
    assert n >= 10 and not any("천재들의" in p for p in out)
