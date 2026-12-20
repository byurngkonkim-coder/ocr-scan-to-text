"""표·도식만 식별자와 함께 제자리에 넣기(2026-12-20). 지켜야 할 것: 본문은 글자 그대로, 자리를 모르면 넣지 않는다,
두 번 돌려도 같다, 사람이 고친 표는 덮어쓰지 않는다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.object_place import items, put

_T = "| 구분 | 수출 | 수입 |\n| --- | --- | --- |\n| 건수 | 10 | 20 |"
_UP = "올해 무역 건수를 구분해 정리하면 아래 표와 같다."
_DN = "표에서 보듯이 수입이 수출보다 두 배 많았다."
_MD = f"# 제1장\n\n[p.5]\n앞 쪽의 본문 문장이다.\n\n[p.6]\n{_UP}\n\n구분 수출 수입 건수 10 20\n\n{_DN}\n\n[p.7]\n뒤 쪽의 본문 문장이다.\n"


def _prose(text):
    """표·식별자를 뺀 줄 — 본문이 그대로인지 본다"""
    return [l for l in text.split("\n") if l.strip() and not l.startswith(("|", "<!--"))]


def test_table_replaces_only_its_broken_lines():
    out, rep = put(_MD, {6: f"{_UP}\n\n{_T}\n\n{_DN}"})
    assert rep == {"done": ["표 p6-1"], "held": {}}
    assert f"{_UP}\n\n<!-- 표 p6-1 -->\n\n{_T}\n\n<!-- /표 p6-1 -->\n\n{_DN}" in out
    assert _prose(out) == [l for l in _prose(_MD) if "구분 수출" not in l]
    assert put(out, {6: f"{_UP}\n\n{_T}\n\n{_DN}"})[0] == out


def test_wrong_page_mark_does_not_move_or_delete_neighbour_text():
    """쪽 표지가 어긋나 옆 쪽 글이 섞여 있어도 그 글은 남는다 — 251권 중 66권에서 41만 자가 지워졌던 까닭."""
    md = _MD.replace(f"[p.6]\n{_UP}", f"{_UP}\n\n다섯째 쪽에 속한 다른 문단이다.\n\n[p.6]").replace("\n\n[p.7]", "\n\n일곱째 쪽에서 넘어온 문단이다.\n\n[p.7]")
    out, _ = put(md, {6: f"{_UP}\n\n{_T}\n\n{_DN}"})
    assert "다섯째 쪽에 속한 다른 문단이다." in out and "일곱째 쪽에서 넘어온 문단이다." in out


def test_unknown_place_is_held_and_text_is_untouched():
    page = f"책에 없는 문장이 표 위에 있다.\n\n| 전혀 | 다른 |\n| --- | --- |\n| 표 | 이다 |\n\n책에 없는 문장이 표 아래에 있다."
    assert put(_MD, {6: page}) == (_MD, {"done": [], "held": {"표 p6-1": "위아래 글을 찾지 못함"}})


def test_empty_identifier_is_filled_and_edited_table_is_kept():
    """OCR 이 남긴 빈 식별자는 채우고, 이미 들어 있는 표(사람이 고쳤을 수 있다)는 두고 글을 다시 찾지 않는다."""
    md = "[p.6]\n엉뚱한 곳.\n\n<!-- 표 p6-1 -->\n<!-- /표 p6-1 -->\n\n끝."
    page = {6: f"{_UP}\n\n{_T}\n\n{_DN}"}
    out, rep = put(md, page)
    assert rep["done"] == ["표 p6-1"] and f"엉뚱한 곳.\n\n<!-- 표 p6-1 -->\n\n{_T}\n\n<!-- /표 p6-1 -->\n\n끝." in out
    edited = out.replace("| 건수 | 10 |", "| 건수 | 11 |")
    assert put(edited, page)[0] == edited


def test_page_that_is_one_table_goes_where_its_broken_lines_are():
    """위아래 글이 없는 쪽(찾아보기·서식) — 그 표의 판독 줄이 뭉친 곳에 넣는다."""
    rows = [("대약진", "53 60 72"), ("도도새의 멸종", "43 44"), ("데이비드 해리스", "216 217"), ("동남아시아", "301 355")]
    md = "[p.5]\n앞 쪽의 본문 문장이다.\n\n[p.6]\n" + "\n".join(f"{a} {b}" for a, b in rows) + "\n\n[p.7]\n뒤 쪽의 본문 문장이다.\n"
    table = "| 항목 | 쪽 |\n| --- | --- |\n" + "\n".join(f"| {a} | {b} |" for a, b in rows)
    out, rep = put(md, {6: table})
    assert rep["done"] == ["표 p6-1"] and "대약진 53" not in out
    assert out.index("앞 쪽의") < out.index("| 대약진") < out.index("뒤 쪽의")


def test_nested_html_table_is_one_object():
    html = "<table>\n<tr><td>\n<table>\n<tr><td>안쪽</td></tr>\n</table>\n</td></tr>\n</table>"
    got = items(f"위 문장이다.\n\n{html}\n\n아래 문장이다.")
    assert [o["md"] for o in got] == [html] and got[0]["dn"] == ["아래 문장이다."]


def test_single_decorative_row_is_not_a_table():
    assert items("제목\n\n| 공 | 병 | 호 |\n\n본문 문장이다.") == []


def test_partly_placed_page_is_not_placed_twice():
    """한 쪽의 표 둘 중 하나만 넣은 책을 다시 돌려도 넣은 표가 두 번 들어가지 않는다."""
    page = {6: f"{_UP}\n\n{_T}\n\n{_DN}\n\n책에 없는 문장이 있다.\n\n| 전혀 | 다른 |\n| --- | --- |\n| 표 | 이다 |\n\n책에 없는 문장이 또 있다."}
    out, rep = put(_MD, page)
    assert rep["done"] == ["표 p6-1"] and "표 p6-2" in rep["held"]
    assert put(out, page)[0] == out


def test_identifiers_are_not_trusted_when_the_count_differs():
    """감지한 상자는 둘인데 받은 표는 하나 — 번호로 채우지 않고 위아래 글로 찾으며, 빈 식별자 하나는 걷어낸다."""
    md = _MD.replace(_UP, "<!-- 표 p6-1 -->\n\n<!-- /표 p6-1 -->\n\n" + _UP).replace(_DN, "<!-- 표 p6-2 -->\n\n<!-- /표 p6-2 -->\n\n" + _DN)
    out, _ = put(md, {6: f"{_UP}\n\n{_T}\n\n{_DN}"})
    assert out.index(_UP) < out.index("<!-- 표 p6-1 -->") < out.index(_T) < out.index(_DN) and out.count(_T) == 1


def test_long_prose_made_of_table_words_is_not_deleted():
    prose = "수출 건수와 수입 건수는 구분하여 적어야 하며 구분하지 않은 건수는 수출과 수입 어느 쪽에도 넣지 않는다."
    out, _ = put(_MD.replace(_DN, f"{prose}\n\n{_DN}"), {6: f"{_UP}\n\n{_T}\n\n{_DN}"})
    assert prose in out


def test_lookalike_tables_on_neighbour_pages_keep_the_page_order():
    """이어진 쪽에 닮은 표가 있어도 뒤 쪽 표가 앞 쪽 표보다 먼저 들어가지 않는다(실물: 컨설팅프랙티스 37·38쪽)."""
    row = lambda n: [f"수행단계 {n} 전략수립 환경분석", f"수행기법 {n} 경쟁세력 분석", f"산출물 {n} 환경분석 보고서"]
    table = lambda n: "| 항목 | 내용 |\n| --- | --- |\n" + "\n".join(f"| {a.split(' ', 1)[0]} | {a.split(' ', 1)[1]} |" for a in row(n))
    md = "[p.37]\n" + "\n".join(row(37)) + "\n\n[p.38]\n" + "\n".join(row(38)) + "\n\n[p.39]\n뒤 쪽의 본문 문장이다.\n"
    out, rep = put(md, {38: table(38), 37: table(37)})
    assert out.index("[p.37]") < out.index("<!-- 표 p37-1 -->") < out.index("[p.38]") < out.index("<!-- 표 p38-1 -->")


def test_unmatched_empty_identifier_does_not_leave_the_old_table_behind():
    """감지는 표 하나, 받은 것은 도식+표(실물: 프로젝트관리 72쪽) — 빈 식별자가 새 표와 옛 판독 표 사이에 남아 표가 두 번 나왔다."""
    old = _T.replace("수출", "수 출")
    md = _MD.replace(_DN, f"<!-- 표 p6-1 -->\n<!-- /표 p6-1 -->\n\n{old}\n\n{_DN}")
    out, rep = put(md, {6: f"[도식]\n\n가 → 나\n\n책에 없는 다른 문장이다.\n\n{_UP}\n\n{_T}\n\n{_DN}"})
    assert "표 p6-2" in rep["done"] and out.count("| 건수") == 1 and "표 p6-1" not in out


def test_running_footer_is_not_used_as_an_anchor():
    """쪽마다 되풀이되는 바닥글 옆에 넣지 않는다(실물: 자주이기는제안서 71쪽 표가 72쪽 바닥글 앞에 놓여 72쪽 표를 밀어냈다)."""
    foot = "Shipley Associates, All rights reserved"
    md = "".join(f"[p.{n}]\n{n}쪽에만 있는 서로 다른 본문 문장 {n}번이다.\n\n{foot}\n\n" for n in (3, 4, 6, 7))
    got = {n: f"{n}쪽에만 있는 서로 다른 본문 문장 {n}번이다.\n\n{foot}" for n in (3, 4)}
    out, rep = put(md, got | {5: f"책에 없는 다섯째 쪽 글이다.\n\n{_T}\n\n{foot}"})
    assert rep["done"] == [] and "표 p5-1" in rep["held"] and out == md


def test_running_footer_on_its_own_page_is_still_an_anchor():
    """제 쪽에 있는 바닥글은 믿는다 — 바닥글을 모두 막자 맞게 들어가던 표 4개가 빠졌다."""
    foot = "Shipley Associates, All rights reserved"
    body = {n: f"{n}쪽에만 있는 서로 다른 본문 문장 {n}번이다." for n in (3, 4, 5, 6)}
    md = "".join(f"[p.{n}]\n{t}\n\n{foot}\n\n" for n, t in body.items())
    got = {n: f"{body[n]}\n\n{foot}" for n in (3, 4)}
    out, rep = put(md, got | {5: f"책에 없는 다섯째 쪽 글이다.\n\n{_T}\n\n{foot}"})
    assert rep["done"] == ["표 p5-1"]
    assert out.index(body[5]) < out.index("<!-- 표 p5-1 -->") < out.index("[p.6]")


def test_blank_form_is_a_table():
    form = "| 성명 | 보유기술 |\n| --- | --- |\n| | |\n| | |"
    assert [o["md"] for o in items(f"투입인력 명단\n\n{form}\n\n작성개요")] == [form]
    assert items("제목\n\n| 공 | 병 |\n| --- | --- |\n| | |\n\n본문") == []          # 장식 글자는 그대로 표가 아니다
