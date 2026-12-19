"""도식 연결 목록 → 글자 상자 그림. 지켜야 할 것: 연결마다 선 하나, 글자를 잃지 않는다, 한글 폭이 맞는다."""
from core import diagram_box as d


def _draw(*lines):
    return d.draw(d.parse(list(lines)))


def test_chain_goes_down_and_branches_fan_out():
    assert "\n".join(_draw("포장 -> 신고 : 공장", "신고 -> 심사", "신고 -> 검사", "검사 -> 수리")) == (
        "┌──────┐\n│ 포장 │\n└──┬───┘\n   │ 공장\n   ▼\n┌──────┐\n│ 신고 │\n└──┬───┘\n"
        "   ├──▶ [ 심사 ]\n   └──▶ [ 검사 ]\n        └──▶ [ 수리 ]")


def test_two_way_cycle_and_shared_box():
    out = _draw("가 -> 나", "나 -> 가", "가 -> 다", "나 -> 다", "다 -> 가")
    text = "\n".join(out)
    assert "◀──▶ [ 나 ]" in text and text.count("▶") == 3          # 연결 4개 중 가↔나, 가↔다 는 한 줄씩
    assert "(같은 상자)" in text


def test_several_boxes_into_one_are_gathered_above_it():
    assert "\n".join(_draw("환경 -> 합치", "사명 -> 합치 : 확인", "합치 -> 끝", "강점 -> 합치")) == (
        "   ┌── [ 환경 ]\n   ├─ 확인 ─ [ 사명 ]\n   ├── [ 강점 ]\n   ▼\n┌──────┐\n│ 합치 │\n└──┬───┘\n   │\n   ▼\n"
        "┌──────┐\n│ 끝   │\n└──────┘")


def test_shared_box_is_drawn_at_the_shallow_place():
    out = _draw("가 -> 나", "나 -> 다", "다 -> 라", "가 -> 라", "라 -> 마")
    assert "   └──▶ [ 라 ]" in out and "        └──▶ [ 마 ]" in out


def test_every_edge_has_one_arrow_in_random_graphs():
    import random
    rnd = random.Random(3)
    for _ in range(300):
        pairs = {(rnd.randrange(7), rnd.randrange(7)) for _ in range(rnd.randrange(1, 12))}
        pairs = [(a, b) for a, b in pairs if a != b and (b, a) not in pairs]
        if not pairs:
            continue
        text = "\n".join(_draw(*(f"상자{a} -> 상자{b} : 선{a}다{b}" for a, b in pairs)))
        assert all(text.count(f"선{a}다{b} ") + text.count(f"선{a}다{b}\n") == 1 for a, b in pairs), text
        assert all(f"상자{n}" in text for p in pairs for n in p)


def test_every_box_line_has_the_same_width():
    out = _draw("아주 긴 상자 글자 " * 8 + "-> 끝", "ABC가나 -> 끝")
    for i, l in enumerate(out):
        if l.startswith("┌"):
            j = next(k for k in range(i, len(out)) if out[k].startswith("└"))
            assert len({d._width(x) for x in out[i:j + 1]}) == 1


def test_unreadable_edges_are_not_drawn():
    assert d.parse(["연결선 없음"]) is None and d.parse([]) is None


def test_text_outside_the_edges_is_kept():
    edges = d.parse(["비전 -> 재무"])
    assert d.leftover(["비전 → 재무", "", "재무", "• 목표값", "• 담당자"], edges) == ["• 목표값", "• 담당자"]
