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


def test_mermaid_escapes_text_and_turns_sideways_when_wide():
    edges = d.parse(['A "가" -> B<1> : 50% #1', "B<1> -> A \"가\""])
    assert d.mermaid(edges) == [
        "flowchart TD", '  n1["A #quot;가#quot;"] <-->|"50% #35;1"| n2["B#lt;1#gt;"]']
    assert d.mermaid(d.parse([f"중심 -> 가지{i}" for i in range(6)]))[0] == "flowchart LR"


def test_arrow_inside_parentheses_is_part_of_the_name():
    assert d.parse(["인보이스 (수출자 -> 수입자 청구) -> 비용분기점"]) == [["인보이스 (수출자 -> 수입자 청구)", "비용분기점", "", False]]
    assert len(d.parse(["가 (열린 괄호 -> 나"])) == 1


def test_only_real_flows_become_mermaid():
    flow = ["제조원가 -> 경쟁 동향 : 높다", "제조원가 -> × : 낮다", "경쟁 동향 -> 시장 전략", "시장 전략 -> 공장"]
    assert d.is_flow(["제조원가  높다  낮다"], flow)                                     # 선 위 글자는 축이 아니다
    assert d.is_flow(["고객 → 저축"], ["고객 -> 저축", "저축 -> 고객"])
    assert not d.is_flow([], ["의사결정 -> 0 : Not Go", "시장 -> 의사결정", "의사결정 -> 0 : Not Go"])   # 이름만 같은 상자
    assert not d.is_flow(["시장성장률", "고", "저"], ["A -> B"])
    assert not d.is_flow(["영향도(세로축)"], ["가 -> 나"])
    assert not d.is_flow([], ["○ -> ?"]) and not d.is_flow([], ["과제 -> (빈 상자 1)"])


def test_mermaid_stays_vertical_when_deeper_than_wide():
    chain = [f"단계{i} -> 단계{i + 1}" for i in range(8)]
    assert d.mermaid(d.parse(chain + [f"단계0 -> 가지{i}" for i in range(5)]))[0] == "flowchart TD"
