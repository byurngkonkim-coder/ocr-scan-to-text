"""AI 교정 — 글자가 든 책(tools/md_pages.py · md_batch.ai_pages): AI 는 줄 번호만 고르고 글자는 PDF 것만 들어간다. 실제로 묻지 않는다."""
import sys
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ENGINE / "tools"))
import md_ask as ma  # noqa: E402
import md_batch as mb  # noqa: E402
import md_check as mc  # noqa: E402
import md_pages as pg  # noqa: E402
import md_swap  # noqa: E402
from core import page_store  # noqa: E402
from core.types import OCREngine, PageResult  # noqa: E402

NL = chr(10)
RAW = ["삭제된 구절들", "성경 구절", "개역성경", "흠정역 성경", "1", "마17:21", "(없음)", "이런 종류는 기도와 금식에 의하지",
       "않고서는 나가지 아니하느니라", "2", "마18:11", "(없음)", "잃어버린 것을 구원하려고 왔느니라", "표 다음에 이어지는 본문이다"]
ROWS = [[[], [2], [3], [4]], [[5], [6], [7], [8, 9]], [[10], [11], [12], [13]]]
FLAT = NL.join(["[p.5]", "# 부록 삭제된 구절들", "", "성경 구절 개역성경", "", "흠정역 성경 1", "", "(없음)", "",
                "이런 종류는 기도와 금식에 의하지 않고서는 나가지 아니하느니라", "", "2 (없음) 잃어버린 것을 구원하려고 왔느니라", "",
                "표 다음에 이어지는 본문이다", "", "[p.6]", "다음 쪽 글이다", ""])


def page(n, lines, figures=()):
    return PageResult(page_num=n, raw_text=NL.join(lines), corrected_text="", engine=OCREngine.RAPIDOCR, confidence=95.0, figures=list(figures))


def item(lines=RAW, lost=(), n=5):
    return {"쪽": n, "줄": list(lines), "빠진": list(lost)}


def test_table_is_built_from_page_lines_and_text_around_it_stays():
    new, done = pg.repair(FLAT, [item()], [{"본문": [], "표": ROWS}])
    assert "| 1 | 마17:21 | (없음) | 이런 종류는 기도와 금식에 의하지 않고서는 나가지 아니하느니라 |" in new
    assert NL + "|  | 성경 구절 | 개역성경 | 흠정역 성경 |" + NL + "|---|---|---|---|" + NL in new
    assert new.startswith("[p.5]" + NL + "# 부록 삭제된 구절들" + NL) and new.count("성경 구절") == 1 and new.count("구원하려고") == 1
    assert new.index("구원하려고") < new.index("표 다음에 이어지는") < new.index("[p.6]" + NL + "다음 쪽 글이다")
    assert [d["종류"] for d in done] == ["표"]


@pytest.mark.parametrize("rows", [
    ROWS[:2] + [[[10], [11], [], [13]]],                       # 줄을 빠뜨림
    ROWS[:2] + [[[10], [11], [12], [13, 13]]],                 # 두 번 씀
    ROWS[:2] + [[[10], [11], [12, 13]]],                       # 칸 수가 다름
    ROWS[:2] + [[[10], [11], [12], [13, 99]]],                 # 없는 줄
    [ROWS[0]]])
def test_table_answer_that_loses_or_repeats_lines_is_thrown_away(rows):
    assert pg.repair(FLAT, [item()], [{"본문": [], "표": rows}]) == (FLAT, [])


def test_table_is_not_put_over_text_that_is_not_in_it():
    md = FLAT.replace("(없음)" + NL, "앞 쪽에서 넘어온 전혀 다른 문장이 여기에 섞여 있다" + NL)
    assert pg.repair(md, [item()], [{"본문": [], "표": ROWS}]) == (md, [])


def test_lost_lines_go_after_the_line_before_them():
    lines = ["첫 문단의 글이다", "너 자신을 알라 소크라테스", "둘째 문단의 글이다"]
    md = NL.join(["[p.5]", "첫 문단의 글이다", "", "둘째 문단의 글이다", ""])
    new, done = pg.repair(md, [item(lines, [2])], [{"본문": [2], "표": []}])
    assert [l for l in new.split(NL) if l] == ["[p.5]", *lines] and done[0]["판독"] == lines[1]
    new, _ = pg.repair(md, [item(["맨 앞에서 빠진 글이다", *lines[::2]], [1])], [{"본문": [1], "표": []}])
    assert [l for l in new.split(NL) if l] == ["[p.5]", "맨 앞에서 빠진 글이다", *lines[::2]]


def test_only_pages_with_trouble_are_asked():
    body = [f"{w} 이야기를 길게 적어 둔 평범한 본문 줄이다" for w in ("사과", "바다", "구름")]
    md = NL.join(["[p.1]", "표지", "", "[p.4]", "# 첫 장", *body, "", FLAT])
    pages = [page(1, ["표지에만 있는 빠진 글자들"]), page(4, body), page(5, RAW), page(6, ["다음 쪽 글이다", "정리하다 빠진 외국어 줄 lost line"])]
    old = NL.join(["[p.5]", "| 가 | 나 |", "|---|---|", ""])
    got = pg.problems(md, pages, old)
    assert [(x["쪽"], x["빠진"]) for x in got] == [(5, []), (6, [2])]
    assert "2★ 정리하다" in pg.prompt(got) and "표지에만" not in pg.prompt(got)
    assert [len(p) for p in pg.packs([(0, x) for x in got])] == [2]


def test_answer_must_cover_every_page_and_only_marked_lines_count():
    two = [item(lost=[8]), item(n=6)]
    good = '설명 [{"쪽": 1, "본문": [8, 3], "표": []}, {"쪽": 2, "본문": [], "표": []}]'
    assert pg.answers(good, two)[0] == {"본문": [8], "표": []}
    for bad in ("", "모름", "[]", '[{"쪽": 1, "본문": [], "표": []}]', '[{"쪽": 1}, {"쪽": 2}]'):
        with pytest.raises(RuntimeError):
            pg.answers(bad, two)


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """표가 줄어 걸린 책 한 권."""
    out, src = mb.prepare(tmp_path / "결과"), tmp_path / "책"
    src.mkdir()
    (src / "가.md").write_text(NL.join(["[p.5]", "| 가 | 나 |", "|---|---|", "| 1 | 2 |", ""]), encoding="utf-8")
    md = mb.work_md(out, "가.md")
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(FLAT, encoding="utf-8")
    page_store.save(mb.work_raw(out, "가.md"), [page(5, RAW), page(6, ["다음 쪽 글이다"])], {})
    mb.append_csv(out / mb.LOG, mb.LOG_COLS, {"시각": "2026-12-27 10:00", "MD": "가.md", "MD 폴더": str(src), "판정": mc.ASK, "까닭": mb.TABLE_LESS,
                                              "교정": mb.BORN, "옛 지문": md_swap.sha(src / "가.md"), "새 지문": md_swap.sha(md)})
    monkeypatch.setattr(ma, "ready", lambda: "")
    return out


def test_book_held_back_for_its_table_passes_once_the_table_is_back(shelf, monkeypatch):
    asked = []
    monkeypatch.setattr(ma, "_talk", lambda text: asked.append(text) or mb.json.dumps([{"쪽": 1, "본문": [], "표": ROWS}]))
    assert mb.main(["AI교정", "--out", str(shelf)]) == 0
    row = next(iter(mb.last_rows(shelf).values()))
    assert len(asked) == 1 and row["판정"] == "합격" and row["까닭"] == "" and row["AI 교정"]
    assert "| 1 | 마17:21 |" in mb.work_md(shelf, "가.md").read_text(encoding="utf-8")
    assert mb.read_csv(shelf / mb.FIXES)[0]["종류"] == "표" and mb.ai_page_todo(shelf) == []


def test_no_answer_leaves_the_book_for_next_time(shelf, monkeypatch):
    monkeypatch.setattr(ma, "_talk", lambda text: "모르겠습니다")
    mb.ai_pages(shelf)
    assert mb.work_md(shelf, "가.md").read_text(encoding="utf-8") == FLAT and len(mb.ai_page_todo(shelf)) == 1
