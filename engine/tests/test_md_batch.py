"""MD 일괄 개선 도구(tools/md_check·md_remake·md_swap·md_batch) — 초격차(2026-12-27)에서 실제로 나온 함정."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE / "tools"))
import md_batch as mb  # noqa: E402
import md_check as mc  # noqa: E402
import md_remake as mr  # noqa: E402
import md_swap  # noqa: E402
from core.types import OCREngine, PageResult  # noqa: E402

NL = chr(10)


@pytest.fixture(autouse=True)
def _no_windows_ocr(monkeypatch):
    """띄어쓰기·오독 교정은 tests/test_md_proof.py 가 시험한다."""
    monkeypatch.setattr(mb.mp, "available", lambda: False)


def page(n, text, figures=(), conf=95.0):
    return PageResult(page_num=n, raw_text=text, corrected_text=text, engine=OCREngine.RAPIDOCR, confidence=conf,
                      figures=list(figures))


def entry(level, title, no=None):
    return {"level": level, "title": title, "page": no}


def book(*lines):
    return NL.join(lines)


def prose(seed, n=6):
    """쪽마다 다른 한글 문장들."""
    syl = "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허고노도로모보소오조초코토포호구누두루무부수우주추쿠투푸후"
    out = []
    for i in range(n):
        w = [syl[(seed * 7 + i * 13 + k * (seed + 3)) % len(syl)] + syl[(seed * 5 + i * 3 + k * 11) % len(syl)] for k in range(9)]
        out.append(" ".join(w) + "다.")
    return out


# ── 재기 ─────────────────────────────────────────────────────────────────────

def test_lost_chapter_is_found_even_when_old_quality_passes():
    """2장·3장 제목이 통째로 빠졌는데 기존 quality 는 합격이었다."""
    import reprocess_book as rb
    toc = [entry(1, "1장 리더"), entry(2, "리더의 일"), entry(1, "2장 조직"), entry(2, "조직도")]
    md = book("# 차례", "", "- 1장 리더", "  - 리더의 일", "- 2장 조직", "  - 조직도", "", "[p.1]", "# 1장 리더", "",
              "## 리더의 일", "", *prose(1), "", "## 조직도", "", *prose(2))
    assert rb.quality(toc, md, md)["ok"]
    m = mc.measure(md, 1)
    assert m["lost_chapters"] == ["2장 조직"] and m["rate"] == .75
    assert any("빠진 장 제목 1" in w for w in mc.score(m, 1)[1])


def test_book_name_on_top_of_toc_is_not_a_lost_chapter():
    md = book("> **문서 정보** — 스캔본", "> - 책: 마흔이 내게 준 선물 · 저자: 함영준", "", "# 차례", "", "- 마흔이 내게 준 선물", "- 1장 세상 앞에", "  - 홀로 서기", "",
              "[p.1]", "# 1장 세상 앞에", "", "## 홀로 서기", "", "글")
    assert mc.toc_state(md)["lost_chapters"] == [] and mc.measure(md)["rate"] == 1
    other = md.replace("# 1장 세상 앞에" + NL + NL, "", 1)
    assert mc.toc_state(other)["lost_chapters"] == ["1장 세상 앞에"]


def test_digital_check_looks_at_a_few_pages_first(tmp_path, monkeypatch):
    import pymupdf
    from core import pdf_text_layer
    calls = []
    monkeypatch.setattr(pdf_text_layer, "analyze", lambda p: calls.append(p))
    for name, text in (("그림.pdf", ""), ("글자.pdf", "enough letters on this page to count")):
        d = pymupdf.open()
        for _ in range(30):
            d.new_page().insert_text((50, 50), text or " ")
        d.save(tmp_path / name)
        assert mc.layer(tmp_path / name) is None
    assert [p.name for p in calls] == ["글자.pdf"]


def test_pdf_with_text_layer_is_rebuilt_from_the_layer(tmp_path, monkeypatch):
    """글자층이 있는 스캔 PDF 는 reread_pdf 가 판독을 거부해 '실패' 로 남았다(말하는 습관을 바꿔라)."""
    import ocr_gradio as og
    from core import page_store, pdf_text_layer as tl
    texts = [NL.join(prose(n)) for n in range(1, 21)]
    texts[4] = ""                                                            # 글자층이 없는 쪽만 그림으로 읽는다
    info = lambda noisy=(): tl.DigitalPdf(texts, 20, 19, True, noisy_pages=list(noisy))
    pdf = tmp_path / "책.pdf"
    import pymupdf
    d = pymupdf.open()
    for _ in range(20):
        d.new_page().insert_text((50, 50), "enough letters on this page to count")
    d.save(pdf)
    monkeypatch.setattr(tl, "analyze", lambda p, repair=False: info())
    assert mc.layer(pdf) == (True, 1)
    args = (40, pdf, "머리말", 20, 20, "없음")
    assert mc.classify(*args, (True, 1))[0] == mc.LAYER and mc.classify(*args, (False, 0))[0] == mc.ASK and mc.classify(*args)[0] == mc.REREAD
    seen = []
    monkeypatch.setattr(og, "_render_page", lambda f, n: n)
    monkeypatch.setattr(og, "_process_page", lambda img, n, *a, **k: (seen.append(n), (page(n, "그림으로 읽은 글"), []))[1])
    pages, _ = mr.read_layer(pdf, tmp_path / "판독.json", tmp_path / "_멈춤")
    assert seen == [5] and pages[4].raw_text == "그림으로 읽은 글" and pages[0].raw_text == texts[0]
    assert mc.raw_state(tmp_path / "판독.json", pdf, 20)["state"] == "맞음" and len(page_store.load(tmp_path / "판독.json")[0]) == 20
    monkeypatch.setattr(tl, "analyze", lambda p, repair=False: info(range(1, 9)))
    assert mc.layer(pdf)[0] is False                                         # 잡음이 많은 글자층은 사람이 정한다


def test_measure_counts_defects():
    md = book("> - 원본 파일: 책.pdf · PDF 4쪽 · 처리일 2026-12-27", "", "[p.1]", "##", "본문( ) 이다", "[p.3]",
              "<!-- 표 p3-1 -->", "<!-- /표 p3-1 -->", "깨진 \ufffd 글자")
    m = mc.measure(md, 4, blank={4})
    assert (m["empty_heads"], m["empty_paren"], m["empty_tables"], m["broken"], m["marks_missing"]) == (1, 1, 1, 1, [2])
    assert mc.header(md) == {"source": "책.pdf", "pages": 4}


@pytest.mark.parametrize("points,pdf,how,pages,head,raw,want", [
    (0, "a.pdf", "머리말", 10, 10, "없음", mc.KEEP),
    (40, "a.pdf", "머리말", 10, 10, "맞음", mc.REMAKE),
    (40, "a.pdf", "머리말", 10, 11, "쪽 맞춤", mc.REMAKE),
    (40, "a.pdf", "머리말", 10, 10, "다름", mc.REREAD),
    (40, None, "", None, 10, "없음", mc.NO_PDF),
    (40, None, "비슷한 이름 PDF 2개", None, 10, "없음", mc.ASK),
    (0, "a.pdf", "책 이름", 10, 20, "맞음", mc.ASK),       # 이름만 비슷한 다른 판
    (40, "a.pdf", "머리말", None, 10, "없음", mc.ASK),
])
def test_classify(points, pdf, how, pages, head, raw, want):
    assert mc.classify(points, pdf and Path(pdf), how, pages, head, raw)[0] == want


def test_book_without_toc_page_is_not_sent_to_remake(tmp_path):
    raw, pdf = tmp_path / "a.json", tmp_path / "가.pdf"
    pdf.write_bytes(b"")
    def state(first):
        rows = [{"page_num": i, "raw_text": first if i == 1 else "글자가 충분히 들어 있는 쪽입니다 그렇습니다"} for i in range(1, 31)]
        raw.write_text(json.dumps({"source": "가.pdf", "total_pages": 30, "pages": rows}), encoding="utf-8")
        return mc.raw_state(raw, pdf, 30)["toc"]
    assert not state("표지") and state("CONTENTS" + NL + "차례") and state(NL.join(f"제목 {i} ··· {i * 7}" for i in range(1, 12)))
    args = (45, pdf, "머리말", 30, 30, "맞음")
    assert mc.classify(*args, no_toc=True)[0] == mc.ASK and mc.classify(*args)[0] == mc.REMAKE


def test_info_folder_is_the_engine_one():
    import reprocess_book as rb
    assert mb.INFO == rb.INFO_DIR


def test_pdf_pairing_prefers_header_name_and_refuses_ambiguity(tmp_path):
    for n in ("초격차_권오현_20261212.pdf", "초격차_권오현_20261209.pdf", "하위/목표_트레이시.pdf"):
        (tmp_path / n).parent.mkdir(exist_ok=True)
        (tmp_path / n).write_bytes(b"")
    idx = mc.PdfIndex(tmp_path)
    md = tmp_path / "20261210_011705_초격차_권오현_20261209.md"
    assert idx.find(md, "초격차_권오현_20261212.pdf")[0].name == "초격차_권오현_20261212.pdf"
    assert idx.find(md, None) == (None, "비슷한 이름 PDF 2개")
    assert idx.find(tmp_path / "20261101_000000_목표_트레이시_20261101.md", None)[1] == "책 이름"


def test_mixed_folder_and_subfolders_but_not_output(tmp_path):
    out = tmp_path / "03_MD개선"
    for n in ("가.md", "하위/나.md", "_의심목록/다.md", "03_MD개선/_작업중/라.md"):
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text("x", encoding="utf-8")
    assert [p.name for p in mc.list_books(tmp_path, out)] == ["가.md", "나.md"]


def test_old_raw_of_other_scan_is_not_used(tmp_path):
    """보관소의 옛 판독 원문(106쪽)을 써서 옛 쪽수가 나왔다 — 지금 PDF(92쪽)와 다르면 쓰지 않는다."""
    raw, pdf = tmp_path / "a.json", tmp_path / "초격차_권오현_20261212.pdf"
    pdf.write_bytes(b"")
    rows = [{"page_num": i, "raw_text": "글자가 충분히 들어 있는 쪽입니다 그렇습니다"} for i in range(1, 107)]
    raw.write_text(json.dumps({"source": "초격차_권오현_20261209.pdf", "total_pages": 106, "pages": rows}), encoding="utf-8")
    assert mc.raw_state(raw, pdf, 92)["state"] == "다름"
    assert mc.raw_state(raw, pdf, 105)["state"] == "쪽 맞춤"
    assert mc.raw_state(raw, pdf, 106)["state"] == "표본 확인"        # 이름의 날짜가 다르다
    assert mc.raw_state(raw, tmp_path / "없음.pdf", None)["state"] == "없음"


# ── 차례와 제목 ──────────────────────────────────────────────────────────────

TOC = [entry(1, "1장 리더의 탄생과 진화"), entry(2, "리더는 뇌처럼 일해야 한다"), entry(2, "독서광이 되어야 하는 이유"),
       entry(1, "2장 조직의 원칙과 시스템"), entry(2, "조직도부터 새로 그려라"), entry(2, "회의는 멘토링이다")]


def pages_for_toc():
    """차례 1쪽 + 본문. '독서광…' 은 특집이라 본문에서는 '뇌처럼…' 보다 앞(2쪽), 장 제목은 그림이라 글자가 없다."""
    return [page(1, book("차례", *(e["title"] for e in TOC))),
            page(2, book("독서광이 되어야 하는 이유", *prose(2))), page(3, book("리더는 뇌처럼 일해야 한다", *prose(3))),
            page(4, book("조직도부터 새로 그려라", *prose(4))), page(5, book("회의는 멘토링이다", *prose(5)))]


def test_guessed_chapter_is_dropped_but_misread_printed_one_is_kept():
    pages = pages_for_toc()
    md = book("# 2장 조직의 원칙과 시스템", "", "## 리더는 뇌처럼 일해야 한다", "", "본문")
    out, n = mr.drop_guessed(md, TOC, pages, {1})
    assert n == 1 and "2장" not in out and "## 리더는 뇌처럼" in out
    pages[3].raw_text = "2장 조직의 원칙과 시스뎀" + NL + pages[3].raw_text      # 본문에 인쇄됐는데 한 글자를 잘못 읽음
    assert mr.drop_guessed(md, TOC, pages, {1}) == (md, 0)


def test_feature_article_out_of_printed_order_is_moved():
    pages = pages_for_toc()
    assert mr.toc_pages(TOC, pages) == {1}
    order, moved = mr.body_order(TOC, pages, {1})
    assert [TOC[i]["title"][:3] for i in order] == ["1장 ", "독서광", "리더는", "2장 ", "조직도", "회의는"]    # 옮긴 글도 제 장 안에
    assert len(moved) == 1


def test_too_many_moves_means_toc_was_misread():
    toc = [entry(1, t) for t in ("하나하나 다른 제목", "둘둘둘 다른 제목", "셋셋셋 다른 제목", "넷넷넷 다른 제목", "닷닷닷 다른 제목", "엿엿엿 다른 제목")]
    pages = [page(10 - i, e["title"]) for i, e in enumerate(toc)]
    assert mr.body_order(toc, pages, set()) == (list(range(6)), [])


def test_chapter_goes_before_first_section_and_doubt_is_reported():
    body = book("## 리더는 뇌처럼 일해야 한다", "", "글", "", "## 회의는 멘토링이다", "", "글")
    toc = [e for e in TOC if "독서광" not in e["title"]]
    out, placed, unsure = mr.place_parents(body, toc)
    lines = [l for l in out.split(NL) if l.startswith("#")]
    assert lines == ["# 1장 리더의 탄생과 진화", "## 리더는 뇌처럼 일해야 한다", "# 2장 조직의 원칙과 시스템", "## 회의는 멘토링이다"]
    assert len(placed) == 2 and unsure == ["2장 조직의 원칙과 시스템"]       # 첫 절(조직도…)이 없어 더 앞에서 시작했을 수 있다


def test_chapter_without_any_section_is_not_invented():
    out, placed, _ = mr.place_parents("## 다른 절", [entry(1, "프롤로그 변신"), entry(1, "1장"), entry(2, "없는 절")])
    assert out == "## 다른 절" and placed == []


def test_joined_toc_line_is_split_only_when_both_parts_are_in_body():
    pages = [page(2, book("리더는 조직의 뇌", *prose(1))), page(3, book("리더의 유형에 따른 4R", *prose(2)))]
    toc = [entry(2, "리더는 조직의 뇌|리더의 유형에 따른 4R"), entry(2, "두 마리 토끼를 잡는|없는 제목입니다")]
    out, n = mr.split_joined(toc, {mc.norm(e["title"]) for e in toc}, pages, set())
    assert n == 1 and [e["title"] for e in out] == ["리더는 조직의 뇌", "리더의 유형에 따른 4R", "두 마리 토끼를 잡는|없는 제목입니다"]


def test_confirmed_title_is_raised_but_same_words_in_a_sentence_are_not():
    pages = [page(2, book("혁신만이 생존이다", *prose(1)))]
    toc = [entry(2, "혁신만이 생존이다")]
    body = book("그는 혁신만이 생존이다 하고 말했다.", "", "앞 문단이 끝났다. 혁신만이 생존이다", "", "뒤 글이다.")
    out, n = mr.place_confirmed(body, toc, pages, set())
    assert n == 1 and "앞 문단이 끝났다." + NL + NL + "## 혁신만이 생존이다" + NL + NL + "뒤 글이다." in out
    assert "그는 혁신만이 생존이다 하고" in out
    twice = book("혁신만이 생존이다", "", "글이다.", "", "혁신만이 생존이다")
    assert mr.place_confirmed(twice, toc, pages, set()) == (twice, 0)            # 어느 쪽인지 모르면 두지 않는다


# ── 쪽 표지와 다듬기 ─────────────────────────────────────────────────────────

def drifted():
    pages = [page(n, book(*prose(n, 12))) for n in (1, 2, 3)]
    first, second, third = (prose(n, 12) for n in (1, 2, 3))
    # [p.2] 가 제자리보다 2쪽 글 열 문장 뒤에 있다
    return pages, book("[p.1]", " ".join(first), "", " ".join(second[:10]), "[p.2]", " ".join(second[10:]), "", "[p.3]", " ".join(third))


def test_mark_far_from_its_page_is_moved_without_touching_text():
    pages, md = drifted()
    out, rep = mr.fix_marks(md, pages)
    assert rep == {"moved": [2], "left": []}
    assert out.index("[p.1]") < out.index("[p.2]") < out.index("[p.3]")
    assert out.split("[p.2]" + NL)[1].startswith(prose(2, 12)[0]) and mc.han(out) == mc.han(md)


def test_missing_marks_are_added_where_page_text_starts():
    pages = [page(n, book(*prose(n))) for n in range(1, 6)]
    pages[3].raw_text = "본문에 없는 다른 글이 적힌 쪽입니다 정말로"
    md = book("# 차례", "", "- 하나", "", "[p.1]", " ".join(prose(1)), "", " ".join(prose(2)) + " " + " ".join(prose(3)), "[p.5]", " ".join(prose(5)))
    out, added = mr.add_marks(md, pages)
    assert added == [2, 3] and mc.han(out) == mc.han(md)
    assert out.split("[p.3]" + NL)[1].startswith(prose(3)[0])
    assert mr.add_marks(md, pages, {2})[1] == [3]


def test_missing_marks_before_first_mark_are_added_too():
    """첫 표지가 24쪽인 책 — 그 앞 글이 색인에서 빠져 8~23쪽 표지를 못 세웠다."""
    pages = [page(n, book(*prose(n))) for n in range(1, 5)]
    md = book("# 차례", "", "- 하나", "  - 둘", "", " ".join(prose(1)), "", " ".join(prose(2)), "", " ".join(prose(3)), "[p.4]", " ".join(prose(4)))
    out, added = mr.add_marks(md, pages)
    pages[1].raw_text = prose(3)[4]                                 # 2쪽을 엉뚱하게 짚어도 이웃 쪽은 산다
    assert set(mr.add_marks(md, pages)[1]) >= {1}
    assert added == [1, 2, 3] and out.index("- 하나") < out.index("[p.1]") < out.index("[p.2]")


def test_toc_page_mark_stuck_in_body_does_not_block_others():
    """차례 쪽(1쪽) 표지가 3쪽 글 뒤에 서 있어 2·3쪽 표지를 못 세우던 책 — 강미라."""
    pages = [page(n, book(*prose(n))) for n in range(1, 5)]
    md = book("# 차례", "", "- 하나", "", " ".join(prose(2)), "", " ".join(prose(3)), "[p.1]", "[p.4]", " ".join(prose(4)))
    out, added = mr.add_marks(md, pages, {1})
    front = md.replace(" ".join(prose(2)), "[p.0]" + NL + "머리 글", 1)
    assert [int(n) for n in mc.MARK_RE.findall(mr.add_marks(front, pages, {1})[0])] == [0, 1, 3, 4]
    assert added == [2, 3] and [int(n) for n in mc.MARK_RE.findall(out)] == [1, 2, 3, 4] and mc.han(out) == mc.han(md)


def test_toc_page_mark_is_not_moved_over_an_earlier_page_mark():
    pages = [page(n, book(*prose(n))) for n in range(1, 8)]
    md = book("[p.1]", " ".join(prose(1)), "", "[p.6]", " ".join(prose(6)), "", "[p.3]", " ".join(prose(3)), "", "[p.5]", "차례 조각", "", "[p.7]", " ".join(prose(7)))
    nums = [int(n) for n in mc.MARK_RE.findall(mr.add_marks(md, pages, {5})[0])]
    assert nums.index(3) < nums.index(5)


def test_text_box_read_as_table_goes_back_to_body():
    """새 판독이 글 상자를 표로 잘못 봐 본문 10%와 상자 제목 61개가 빠졌다(뒤죽박죽 252쪽). 짧은 주석·그림 설명·진짜 표는 그대로."""
    box = "[표 201]" + NL + "> [주] 경영플러스 상자 제목" + NL + "> " + " ".join(prose(9))
    table, pic, empty = "[표 1]" + NL + "| 가 | 나 |", "[표 2]" + NL + "[그림] 그림 속 글", "[표 202]"
    raw = book(*prose(1), "⟨TABLE:1-201⟩", "⟨TABLE:1-1⟩", "⟨TABLE:1-2⟩", "⟨TABLE:1-202⟩", "끝 문장이다.")
    p = page(1, raw, [box, table, pic, empty])
    assert mr.unbox([p]) == 1 and p.figures == [table, pic]
    lines = p.raw_text.split(NL)
    assert lines[6:8] == ["경영플러스 상자 제목", " ".join(prose(9))] and "TABLE:1-20" not in p.raw_text and "⟨TABLE:1-1⟩" in p.raw_text
    note = "[표 201]" + NL + "> [주] 짧은 주석"
    q = [page(n, NL.join(prose(n)), [note] if n == 1 else []) for n in range(1, 9)]
    assert mr.unbox(q) == 0 and q[0].figures == [note]


def test_quiz_blanks_come_back_only_where_printed():
    """문제집의 빈칸은 정제가 문장 중간 것을 지운다. 못 읽은 한자 자리('효제()')는 되살리지 않는다."""
    say = lambda n: [w.rstrip("다.") for w in prose(n)]
    pages = [page(n, book(f"{say(n)[0]} ( )은 {say(n)[1]}", say(n)[2] + "() " + say(n)[3])) for n in range(1, 13)]
    clean = NL.join(f"[p.{n}]" + NL + f"{say(n)[0]} 은 {say(n)[1]}" + NL + NL + f"{say(n)[2]} {say(n)[3]}" for n in range(1, 13))
    out, n = mr.restore_blanks(clean, pages)
    assert n >= 12 and f"{say(3)[0]} ( )은 {say(3)[1]}" in out and mc.han(out) == mc.han(clean)
    assert mc.measure(out)["empty_paren"] == 0
    hanja = [page(n, f"{say(n)[0]}()은 {say(n)[1]}") for n in range(1, 13)]
    assert mr.restore_blanks(clean, hanja) == (clean, 0)


def test_titles_are_found_by_order_when_printed_in_several_lines_or_twice():
    """제목이 여러 줄로 인쇄되거나(잡문집) 다른 쪽에도 나오면(프로젝트 전문가) 앞뒤 순서로 자리를 고른다."""
    toc = [entry(1, "첫째 마당 이야기"), entry(1, "포스트 세계로부터의 질문"), entry(1, "설계 단계 살펴보기"), entry(1, "마지막 당부의 말")]
    pages = [page(1, book("첫째 마당 이야기", *prose(1))), page(2, book(*prose(2), "설계 단계 살펴보기", *prose(12))),
             page(3, book("포스트", "세계로부터의", "질문", *prose(3))), page(4, book("설계 단계 살펴보기", *prose(4))),
             page(5, book("마지막 당부의 말", *prose(5)))]
    body = book("[p.1]", "# 첫째 마당 이야기", "", " ".join(prose(1)), "", "[p.2]", " ".join(prose(2)), "", "설계 단계 살펴보기", "", " ".join(prose(12)), "",
                "[p.3]", "포스트 세계로부터의 질문 " + " ".join(prose(3)), "", "[p.4]", "설계 단계 살펴보기", "", " ".join(prose(4)), "",
                "[p.5]", "# 마지막 당부의 말", "", " ".join(prose(5)))
    out, done = mr.place_located(body, toc, pages, set())
    assert done == ["포스트 세계로부터의 질문", "설계 단계 살펴보기"] and mc.han(out) == mc.han(body)
    assert out.index("[p.4]") < out.index("# 설계 단계 살펴보기") and out.count("설계 단계 살펴보기") == 2


def test_misplaced_heading_does_not_hide_the_real_spot():
    """앞에 있어야 할 제목이 뒤에 잘못 서 있으면 그 사이 제목을 하나도 못 찾았다(전략을 보는 시각)."""
    toc = [entry(1, "감수의 글을 쓰며"), entry(1, "떠도는 인용 구절"), entry(1, "스위트스팟을 공략하라"), entry(1, "마지막 당부의 말")]
    pages = [page(1, book("감수의 글을 쓰며", *prose(1))), page(2, book("스위트스팟을 공략하라", *prose(2), *prose(4))), page(3, book("마지막 당부의 말", *prose(3)))]
    body = book("# 감수의 글을 쓰며", "", " ".join(prose(1)), "", "스위트스팟을 공략하라", "", " ".join(prose(2)), "", "# 떠도는 인용 구절", "", " ".join(prose(4)), "",
                "# 마지막 당부의 말", "", " ".join(prose(3)))
    assert mr.place_located(body, toc, pages, set())[1] == ["스위트스팟을 공략하라"]


def test_title_words_inside_a_sentence_are_not_cut_out():
    toc = [entry(1, "첫째 마당"), entry(1, "조직의 힘"), entry(1, "둘째 마당")]
    pages = [page(1, book("첫째 마당", *prose(1), "그것이 바로 우리가 말하는", "조직의 힘", "이라고 할 수 있으며", *prose(2), "둘째 마당", *prose(3)))]
    body = book("[p.1]", "# 첫째 마당", "", " ".join(prose(1)) + " 그것이 바로 우리가 말하는 조직의 힘이라고 할 수 있으며 " + " ".join(prose(2)), "", "# 둘째 마당", "", " ".join(prose(3)))
    assert mr.place_located(body, toc, pages, set()) == (body, [])


def test_page_of_short_lines_gets_its_mark():
    pages = [page(n, book(*prose(n))) for n in range(1, 4)]
    short = "하늘땅 별달해 바람꽃 구름비 산들강"
    pages[1].raw_text = short.replace(" ", NL)
    md = book("[p.1]", " ".join(prose(1)), "", short, "", "[p.3]", " ".join(prose(3)))
    assert mr.add_marks(md, pages)[1] == [2]


def test_heading_stands_on_the_page_where_it_is_printed():
    pages = [page(n, book(*top, *prose(n))) for n, top in ((1, ["첫째 큰 제목 이야기"]), (2, ["둘째 큰 제목 이야기"]), (3, []), (4, ["넷째 큰 제목 이야기"]))]
    md = book("[p.1]", "# 첫째 큰 제목 이야기", "", *prose(1), "", "# 둘째 큰 제목 이야기", "", "[p.2]", "", *prose(2), "", "## 넷째 큰 제목 이야기", "",
              *prose(2, 1), "", "[p.3]", *prose(3), "", "[p.4]", *prose(4))
    assert len(mr.wrong_heads(md, pages, set())) == 2
    new, moved = mr.settle_heads(md, pages, set())
    assert moved == ["넷째 큰 제목 이야기"] and mr.wrong_heads(new, pages, set()) == []
    assert "[p.2]" + NL + "# 둘째 큰 제목 이야기" in new and "[p.4]" + NL + "## 넷째 큰 제목 이야기" in new
    assert sorted(x for x in new.split(NL) if x) == sorted(x for x in md.split(NL) if x)            # 옮기기만 한다
    assert mr.settle_heads(new, pages, set()) == (new, [])
    told = mr.settle_heads(md, pages, set(), {mc.norm("넷째 큰 제목 이야기"): 3})[0]                        # 사람이 적은 쪽이 먼저다
    assert "[p.3]" + NL + "## 넷째 큰 제목 이야기" in told


def test_heading_set_too_early_goes_to_its_first_printed_page():
    pages = [page(n, book(*top, *prose(n))) for n, top in ((1, []), (2, ["1", "모든 것은 관계에서"]), (3, ["모든 것은 관계에서"]))]
    md = book("[p.1]", "## 1 모든 것은 관계에서", "", *prose(1), "", "[p.2]", *prose(2), "", "[p.3]", *prose(3))
    new, moved = mr.settle_heads(md, pages, set())
    assert len(moved) == 1 and "[p.2]" + NL + "## 1 모든 것은 관계에서" in new and mr.wrong_heads(new, pages, set()) == []


def test_title_page_heading_is_not_pushed_to_the_next_page():
    pages = [page(1, "첫째 큰 제목 이야기"), page(2, book(*prose(2)))]
    md = book("[p.1]", "# 첫째 큰 제목 이야기", "", "[p.2]", *prose(2))
    assert mr.settle_heads(md, pages, set())[0] == md


def test_running_heads_are_cut_from_page_ends_but_repeated_body_lines_stay():
    verse = "사랑하는 자들아 영을 다 믿지 말고"
    pages = [page(n, book("마음 전쟁 끝내기", *prose(n), *([verse] if n in (3, 9) else []), f"{n + 4}")) for n in range(1, 31)]
    pages[0].corrected_text = "옛 정제본"
    pages[4].raw_text = book("마음 전쟁 끝내기", "그는 마음 전쟁 끝내기 라는 책을 읽었다", *prose(5), "1998")
    assert mr.strip_running(pages) == 59 and pages[0].corrected_text == ""
    left = NL.join(p.raw_text for p in pages)
    assert left.count("마음 전쟁 끝내기") == 1 and left.count(verse) == 2 and "1998" in left
    assert mr.strip_running([page(n, book(*prose(n))) for n in range(1, 31)]) == 0


def test_chapter_name_beside_page_number_is_cut():
    pages = [page(n, book(*prose(n), *(["3 마음은 전쟁터다"] if n in (10, 12, 14) else ["같은 끝 줄이다"] if n in (2, 15, 28) else []), str(n))) for n in range(1, 31)]
    mr.strip_running(pages)
    left = NL.join(p.raw_text for p in pages)
    assert "전쟁터" not in left and left.count("같은 끝 줄이다") == 3


def test_chapter_number_before_running_head_and_title_printed_only_there():
    pages = [page(n, book(*prose(n), *([f"02_천사들의 창조 {n}"] if n > 9 else [str(n)]))) for n in range(1, 31)]
    kept = {}
    assert mr.strip_running(pages, kept) == 30 and "창조" not in NL.join(p.raw_text for p in pages)
    md = book(*[x for n in range(1, 31) for x in (f"[p.{n}]", *(["## 천사들의 창조"] if n == 4 else []), *prose(n), "")])
    assert mr.wrong_heads(md, pages, set()) == [] and mr.wrong_heads(md, pages, set(), running=kept) == ["천사들의 창조"]
    assert "[p.10]" + NL + "## 천사들의 창조" in mr.settle_heads(md, pages, set(), running=kept)[0]


def test_foreign_and_repeated_lines_of_pdf_text_come_back_in_place():
    ja, a, b = "自分を探すための旅行ですか いいえ", prose(1), prose(2)
    pages = [page(3, book(a[0], ja, a[1])), page(4, book(*b))]
    md = book("[p.3]", a[0], "", a[1], "", "[p.4]", *b)
    new, back = mr.restore_rows(md, pages, set())
    assert back == [ja] and new.index(a[0]) < new.index(ja) < new.index(a[1]) and mr.restore_rows(new, pages, set())[1] == []


def test_wrong_marks_are_removed_before_adding():
    """뒤 쪽 표지([p.7])가 책 앞에 서서 3~6쪽을 막던 책 — 짐 콜린스 403쪽에 표지 43개."""
    pages = [page(n, book(*prose(n))) for n in range(1, 9)]
    md = book("# 차례", "", "- 하나", "", "[p.1]", " ".join(prose(1)), "", "[p.7]", *[" ".join(prose(n)) + NL for n in range(2, 9)])
    out, added = mr.add_marks(md, pages)
    assert [int(n) for n in mc.MARK_RE.findall(out)] == list(range(1, 9)) and 7 in added and mc.han(out) == mc.han(md)


def test_first_sentence_of_page_is_not_left_on_previous_page():
    pages = [page(1, book(*prose(1))), page(2, book(*prose(2)))]
    a, b = prose(1), prose(2)
    md = book("[p.1]", " ".join(a) + " " + b[0], "[p.2]", " ".join(b[1:]))
    out, rep = mr.fix_marks(md, pages)
    assert rep["moved"] == [2] and out.split("[p.2]" + NL)[1].startswith(b[0])
    assert mr.fix_marks(out, pages)[0] == out


def test_tidy_removes_empty_heading_and_table_but_keeps_page_mark_and_filled_table():
    full = book("<!-- 표 p4-1 -->", "", "| 가 | 나 |", "", "<!-- /표 p4-1 -->")
    md = book("## ", "", "글", "", "<!-- 표 p3-1 -->", "[p.4]", "<!-- /표 p3-1 -->", "이어진 글", "", full, "", "## 진짜 제목", "", "##")
    out, a, b = mr.tidy(md)
    assert (a, b) == (2, 1) and "[p.4]" + NL + "이어진 글" in out and full in out and "## 진짜 제목" in out
    m = mc.measure(out)
    assert (m["empty_heads"], m["empty_tables"]) == (0, 0)


def test_toc_residue_before_first_body_page_is_cut_and_real_text_is_kept():
    pages = pages_for_toc()
    body = " ".join(prose(2))
    pages[1].raw_text = book(*prose(2))
    junk = "리더는 뇌처럼 일해야 한다|독서광이 되어야 하는 이유 조직도부터 새로 그려라"
    md = book("[p.1]", "표지에 있던 다른 글 " + junk + " " + body, "[p.2]", "뒤")
    out, n = mr.drop_residue(md, TOC, pages, {1})
    assert n > 20 and "표지에 있던 다른 글" in out and "뇌처럼" not in out and body in out
    real = book("[p.1]", "머리글로 쓴 진짜 문장이 여기에 길게 이어지고 있습니다. " + body, "[p.2]", "뒤")
    assert mr.drop_residue(real, TOC, pages, {1}) == (real, 0)


def test_saved_tables_follow_renumbered_pages(made, tmp_path, monkeypatch):
    """PDF 에서 쪽을 뺀 책 — 받아 둔 표를 새 쪽 번호로 끼운다. 번호를 모르면 아예 넣지 않는다."""
    import reprocess_book as rb
    from core import figure_enrich
    go, pages = made
    md, _, _ = rb.refine_from_pages(None)
    row = prose(3)
    table = book(row[2], "", "| 가격 | 수량 |", "| --- | --- |", "| 백원 | 열개 |", "", row[3])
    monkeypatch.setattr(figure_enrich, "_read_cache", lambda p: {"5": {"md": table}, "2": {"md": table}})
    monkeypatch.setattr(rb, "refine_from_pages", lambda raw: (md, pages, {"renumbered": {"1": 1, "3": 2, "5": 3}}))
    new, rep = mr.rebuild_book(tmp_path / "a.json", "책", "책_저자.pdf", tmp_path / "없음", tmp_path / "옛.md")
    assert "<!-- 표 p3-1 -->" in new and "p2-1" not in new and new.count("| 백원 | 열개 |") == 1
    assert new.index("[p.3]") < new.index("| 백원") < new.index("[p.4]")
    assert figure_enrich.CACHE_DIR is None                                  # 엔진의 전역값은 되돌려 놓는다


# ── 누락 대조와 판정 ─────────────────────────────────────────────────────────

def test_quote_box_in_figures_counts_as_read():
    """인용 상자는 raw_text 가 아니라 figures 에 들어간다 — 둘 다 봐야 오탐이 없다."""
    box = "첫째 지시는 많이 하지 않고 질문을 많이 한다"
    p = page(1, "본문", ["[표 201]" + NL + "> " + box])
    assert box in mr.page_text(p)
    assert mr.lost_lines([box], mr.page_text(p)) == [] and mr.lost_lines([box], "다른 글") == [box]


@pytest.fixture
def made(tmp_path, monkeypatch):
    """rebuild_book 을 OCR·정제 없이 — 정제본은 '3장' 이 엉뚱한 쪽에 끼어든 모양으로."""
    import reprocess_book as rb
    from core import remake_md, storage_manager
    pages = pages_for_toc()

    def no(*_):
        raise AssertionError("보관소의 옛 원문을 보면 안 된다")
    monkeypatch.setattr(remake_md, "_raw_copy", no)
    monkeypatch.setattr(storage_manager, "page_file_path", no)
    toc = NL.join("  " * (e["level"] - 1) + "- " + e["title"] for e in TOC)
    md = book("# 차례", "", toc, "", "# 2장 조직의 원칙과 시스템", "", "독서광이 되어야 하는 이유", "", " ".join(prose(2)), "",
              "리더는 뇌처럼 일해야 한다", "", " ".join(prose(3)), "", "조직도부터 새로 그려라", "", " ".join(prose(4)), "",
              "회의는 멘토링이다", "", " ".join(prose(5)))
    monkeypatch.setattr(rb, "refine_from_pages", lambda raw: (md, pages, {}))

    def go(info=""):
        f = tmp_path / "정보.txt"
        if info:
            f.write_text(info, encoding="utf-8")
        return mr.rebuild_book(tmp_path / "원문.json", "책", "책_저자.pdf", f)
    return go, pages


def test_rebuild_places_all_headings_and_keeps_printed_toc_order(made):
    go, pages = made
    md, rep = go()
    assert "PDF 5쪽" in md and rep["dropped"] == 1
    toc, body = md.split("# 1장", 1)
    body = "# 1장" + body
    assert [l.strip()[2:] for l in toc.split(NL) if l.strip().startswith("- ")] == [e["title"] for e in TOC]   # 목록은 인쇄 순서
    heads = [l.lstrip("# ") for l in body.split(NL) if l.startswith("#")]
    assert heads == ["1장 리더의 탄생과 진화", "독서광이 되어야 하는 이유", "리더는 뇌처럼 일해야 한다", "2장 조직의 원칙과 시스템",
                     "조직도부터 새로 그려라", "회의는 멘토링이다"]
    assert mc.toc_state(md)["missing"] == []


def test_human_info_file_wins_and_page_hint_places_prologue(made):
    go, pages = made
    md, rep = go(book("책: 사람이 적은 제목", "저자: 사람", "", "차례: 확인함", "들어가며 새 글 @2", "1장 리더의 탄생과 진화",
                      "  독서광이 되어야 하는 이유", "  리더는 뇌처럼 일해야 한다", "2장 조직의 원칙과 시스템",
                      "  조직도부터 새로 그려라", "  회의는 멘토링이다"))
    assert rep["from_info"] and "들어가며 새 글" in rep["placed"] and "@" not in md
    assert "책: 사람이 적은 제목" in md
    at = md.index(NL + "# 들어가며 새 글")
    assert md.index("[p.2]") < at < md.index("[p.3]")


def test_judge_accepts_good_book_and_names_each_trap(made):
    go, pages = made
    md, rep = go()
    old = book("> - 원본 파일: 책.pdf · PDF 5쪽 · 처리일 2026-10-01", "> - 장·절: 차례를 찾지 못해 장·절 정비 없이 정제", "",
               *[" ".join(prose(n)) for n in (2, 3, 4, 5)])
    rep["unsure"] = []
    assert mr.judge(old, md, rep, 5)[0] == []
    says = lambda new, r=rep, total=5, o=old: " / ".join(mr.judge(o, new, r, total)[0])
    assert "본문에 없는 장 제목 1" in says(md.replace(NL + "# 2장 조직의 원칙과 시스템" + NL, NL))
    assert "자리를 확신할 수 없는 장 제목" in says(md, {**rep, "unsure": ["2장 조직의 원칙과 시스템"]})
    assert "어긋난 쪽 표지" in says(md, {**rep, "marks_left": [(3, 1200)]})
    assert "빈 제목" in says(md + NL + "##" + NL)
    assert "PDF 6쪽" in says(md, total=6)
    assert "옛 MD 에만 있는 글" in says(md, o=old + NL + " ".join(prose(9, 40)))
    assert "표·도식 줄어듦" in says(md, o=old + NL + "```mermaid" + NL + "```")
    assert "나아진 것이 없음" in says(md, o=md)
    assert "줄어듦(옛 MD" in says(md, o=old + NL + " ".join(prose(9, 14)))           # 1% 넘게 줄면 교체하지 않는다
    pages[2].review_reason = "처리 오류: x"
    assert "읽지 못한 쪽 [3]" in says(md)


def test_judge_does_not_count_text_before_first_mark_as_lost(made):
    go, pages = made
    md, rep = go()
    assert not [w for w in mr.judge(md, md.replace("[p.2]" + NL, ""), rep, 5)[0] if "없는 줄" in w]


def test_judge_catches_text_lost_from_reading(made):
    go, pages = made
    md, rep = go()
    pages[4].raw_text += NL + NL.join(prose(11, 12))
    assert any("새 MD 에 없는 줄" in w for w in mr.judge(md, md, rep, 5)[0])


# ── 쪽 맞춤 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("gone", [[7], [1], [20], [5, 6], [3, 15]])
def test_align_raw_finds_pages_removed_from_pdf(gone):
    pages = [page(n, book(*prose(n)), [f"[표 101]{NL}<!-- 표 p{n}-1 -->"]) for n in range(1, 21)]
    left = [p.raw_text for p in pages if p.page_num not in gone]
    read = []
    out, moved = mr.align_raw(pages, len(left), lambda n: read.append(n) or left[n - 1])
    assert sorted(moved.values()) == list(range(1, len(left) + 1)) and not set(gone) & set(moved)
    assert [p.raw_text for p in out] == left and [p.page_num for p in out] == list(range(1, len(left) + 1))
    assert out[9].figures[0].endswith("<!-- 표 p10-1 -->") and len(read) < 20


def test_align_raw_is_not_fooled_by_twin_cover_pages():
    """겉표지와 속표지가 닮아 첫 쪽이 원문 2쪽과 조금 더 비슷해도 — 매니지먼트2(698 → 697쪽)."""
    pages = [page(n, book(*prose(n))) for n in range(1, 21)]
    pages[1].raw_text = pages[0].raw_text + NL + "속표지에만 있는 글"
    left = [p.raw_text for p in pages if p.page_num != 15]
    out, moved = mr.align_raw(pages, 19, lambda n: pages[1].raw_text if n == 1 else left[n - 1])
    assert 15 not in moved and moved[16] == 15 and moved[1] == 1


def test_align_raw_refuses_another_book():
    pages = [page(n, book(*prose(n))) for n in range(1, 11)]
    assert mr.align_raw(pages, 10, lambda n: "전혀 다른 책의 글이 여기 있습니다 " * 5 + str(n)) is None


def test_old_toc_is_used_when_it_fits_body_better(tmp_path, monkeypatch, made):
    """지금 엔진이 차례 줄을 뭉쳐 읽는 책(손자병법) — 옛 MD 의 차례가 본문과 더 맞으면 그것을 쓴다."""
    import reprocess_book as rb
    go, pages = made
    md, _, _ = rb.refine_from_pages(None)
    i, j = md.index("- 1장"), md.index("# 2장")
    joined = md[:i] + "- " + " ".join(e["title"] for e in TOC) + NL + NL + md[j:]
    monkeypatch.setattr(rb, "refine_from_pages", lambda raw: (joined, pages, {}))
    run = lambda toc: mr.rebuild_book(tmp_path / "a.json", "책", "책.pdf", tmp_path / "없음", None, toc)
    assert mc.measure(run([dict(e) for e in TOC])[0])["rate"] == 1
    assert run([entry(1, "본문에 없는 차례 하나")])[1]["old_toc"] is False


# ── 유료 호출 차단 ───────────────────────────────────────────────────────────

def test_worker_cannot_reach_outside_or_call_paid_reader():
    code = """
import sys, socket
sys.path[:0] = [r'%s', r'%s']
import md_batch
md_batch._limit(1)
from core import claude_vision, gemini_vision, ollama_vision, vision, llm_corrector
from md_remake import PaidCallBlocked
for f in (claude_vision.run, gemini_vision.run, gemini_vision.run_text, ollama_vision.run):
    try: f(None)
    except PaidCallBlocked: pass
    else: sys.exit('유료 판독이 불림')
assert not llm_corrector.is_available()
for host in ('api.anthropic.com', '8.8.8.8'):
    try: socket.create_connection((host, 443), timeout=3)
    except (PaidCallBlocked, OSError) as e: assert isinstance(e, PaidCallBlocked) or isinstance(e, socket.gaierror), e
    else: sys.exit('밖으로 연결됨')
# 신뢰도가 바닥인 쪽 — 원래는 Vision 으로 넘어가는 길이다
import ocr_gradio as og
from PIL import Image
from core.types import OCRResult, OCREngine
import numpy as np
called = []
og.claude_vision.is_available = lambda: True
og.claude_vision.run = lambda *a, **k: called.append(1)
page, logs = og._process_page(Image.fromarray(np.random.default_rng(1).integers(0, 255, (900, 700), 'uint8')).convert('RGB'),
                              1, 'kor+eng', False, True, True, False, 0, correct=False)
assert not called, logs
print('막힘')
""" % (ENGINE / "tools", ENGINE)
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, encoding="utf-8", timeout=240)
    assert r.returncode == 0 and "막힘" in r.stdout, r.stdout + r.stderr


# ── 교체 ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def swap_box(tmp_path):
    old, new, trash = tmp_path / "f" / "책.md", tmp_path / "새" / "책.md", tmp_path / "휴지통"
    for p, t in ((old, "옛 글"), (new, "새 글")):
        p.parent.mkdir()
        p.write_text(t, encoding="utf-8")
    trash.mkdir()

    def recycle(p):
        shutil.move(p, trash / p.name)
    find = lambda p: trash / p.name if (trash / p.name).exists() else None
    return old, new, trash, recycle, find


def test_swap_keeps_verified_old_copy_then_overwrites(swap_box, tmp_path):
    old, new, trash, recycle, find = swap_box
    a, b = md_swap.sha(old), md_swap.sha(new)
    md_swap.swap(old, new, a, b, tmp_path / "사본", recycle, find)
    assert old.read_text(encoding="utf-8") == "새 글" and md_swap.sha(trash / "책.md") == a
    assert [p.name for p in old.parent.iterdir()] == ["책.md"]


def test_swap_stops_before_touching_original(swap_box, tmp_path, monkeypatch):
    old, new, trash, recycle, find = swap_box
    monkeypatch.setattr(md_swap.time, "sleep", lambda _: None)
    a, b = md_swap.sha(old), md_swap.sha(new)
    lose = lambda p: p.unlink()                                      # 휴지통에 들어가지 않고 지워짐
    spoil = lambda p: (trash / p.name).write_text("다른 글", encoding="utf-8") and p.unlink()
    for n, (x, y, rec, why) in enumerate([("0", b, recycle, "옛 MD 가"), (a, "0", recycle, "새 MD 가"),
                                          (a, b, lose, "휴지통에서"), (a, b, spoil, "휴지통에서")]):
        with pytest.raises(md_swap.SwapError, match=why):
            md_swap.swap(old, new, x, y, tmp_path / f"사본{n}", rec, find)
        assert old.read_text(encoding="utf-8") == "옛 글"


def log_row(md_dir, name, verdict, old, new):
    return {"시각": "2026-12-27 10:00", "MD": name, "MD 폴더": str(md_dir), "판정": verdict, "까닭": "",
            "옛 지문": md_swap.sha(old), "새 지문": md_swap.sha(new)}


def test_only_passed_and_unchanged_books_can_be_replaced(tmp_path, monkeypatch):
    out, src = mb.prepare(tmp_path / "결과"), tmp_path / "책"
    (out / mb.WORK_DIR).mkdir()
    src.mkdir()
    for n, v in (("가.md", "합격"), ("나.md", "확인 필요"), ("다.md", "합격"), ("라.md", "합격")):
        (src / n).write_text("옛 " + n, encoding="utf-8")
        new_p = mb.work_md(out, n)
        new_p.write_text("새 " + n, encoding="utf-8")
        mb.append_csv(out / mb.LOG, mb.LOG_COLS, log_row(src, n, v, src / n, new_p))
    (src / "다.md").write_text("사용자가 그 뒤에 고침", encoding="utf-8")
    mb.append_csv(out / mb.LOG, mb.LOG_COLS, log_row(src, "라.md", "확인 필요", src / "라.md", mb.work_md(out, "라.md")))   # 다시 했더니 불합격
    assert [r["MD"] for r in mb.ready(out)] == ["가.md"]
    seen = []
    monkeypatch.setattr(md_swap, "swap", lambda old, *a, **k: seen.append(old.name) or {"bin": "", "copy": ""})
    assert mb.replace(out, ["가.md", "나.md", "다.md", "라.md"], Path("C:/없는폴더")) == 3
    assert seen == ["가.md"]
    assert [r["결과"] for r in mb.read_csv(out / mb.SWAPS)] == ["교체", "교체 안 함", "교체 안 함", "교체 안 함"]
    with pytest.raises(SystemExit):
        mb.replace(out, ["가.md"], Path("F:/사본"))


# ── 파일과 순서 ──────────────────────────────────────────────────────────────

def test_csv_has_bom_and_excel_cp949_is_read_back(tmp_path):
    p = tmp_path / "점검표.csv"
    mb.append_csv(p, ["MD", "판정"], {"MD": "가", "판정": "합격"})
    mb.append_csv(p, ["MD", "판정"], {"MD": "나", "판정": "실패"})
    raw = p.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\xef\xbb\xbf") == 1
    p.write_bytes(raw.decode("utf-8-sig").encode("cp949"))
    assert [r["MD"] for r in mb.read_csv(p)] == ["가", "나"]


def test_pick_takes_worst_first_skips_done_and_unchecked(tmp_path):
    out = mb.prepare(tmp_path / "결과")
    mb.save_settings({"md_dir": "M", "pdf_dir": "P"}, out)
    row = lambda n, s, k=mc.REMAKE, o="O": {"고름": o, "MD": n, "나쁜 점수": s, "갈래": k}
    mb.write_csv(out / "진단_20261227_100000.csv", mb.DIAG_COLS, [
        row("작음", 9), row("큼", 80), row("뺌", 90, o=""), row("그대로", 0, mc.KEEP, "O"), row("다시읽기", 50, mc.REREAD), row("했음", 99)])
    mb.append_csv(out / mb.LOG, mb.LOG_COLS, {"시각": "2026-12-27 10:00", "MD": "했음", "MD 폴더": "M", "판정": "확인 필요", "까닭": ""})
    names = lambda *a: [r["MD"] for r in mb.pick(out, *a)]
    assert names(0, "모두") == ["큼", "다시읽기", "작음"] and names(1, "모두") == ["큼"]
    assert names(0, "재판독") == ["다시읽기"]
    mb.append_csv(out / mb.LOG, mb.LOG_COLS, {"시각": "2026-12-27 10:00", "MD": "큼", "MD 폴더": "M", "판정": "실패", "까닭": "x"})
    assert names(0, "모두") == ["다시읽기", "작음", "큼"]                       # 실패는 다시 하되 맨 뒤에
    (out / "_책정보").mkdir()
    (out / "_책정보" / "했음.txt").write_text("책: x", encoding="utf-8")        # 사람이 차례를 고쳐 넣으면 다시 한다
    assert names(1, "모두") == ["했음"]
    assert mb.mc.LAYER in mb.WORK


def test_stop_file_and_output_folder_rules(tmp_path):
    out = mb.prepare(tmp_path / "결과")
    assert (out / ".gitignore").read_text(encoding="utf-8").strip() == "*"
    (out / mb.STOP).write_text("", encoding="utf-8")
    assert mb.improve_one(tmp_path, tmp_path, out, "가.md", "가.pdf", mc.REMAKE) is None
    with mb.Lock(out), pytest.raises(SystemExit):
        mb.Lock(out).__enter__()


def test_info_file_that_cannot_be_read_is_reported(tmp_path, monkeypatch):
    """'차례:' 가 첫 줄이면 통째로 무시된다 — 고쳐 넣은 사람이 모르고 지나가지 않게 까닭에 남긴다."""
    import pymupdf
    from core import page_store, typo_suspects
    monkeypatch.setattr(mr, "local_only", lambda: None)
    monkeypatch.setattr(typo_suspects, "find", lambda text: [])
    pages = [page(1, NL.join(prose(1))), PageResult(page_num=2, raw_text="", corrected_text="", engine=OCREngine.RAPIDOCR, confidence=0, is_blank=True)]
    rep = {"from_info": False, "pages": pages, "placed": [], "marks_moved": [], "empty_tables": 0, "old_toc": False, "blanks": 0}
    monkeypatch.setattr(mr, "rebuild_book", lambda *a, **k: ("# 차례" + NL, rep))
    nums = dict.fromkeys(("score", "rate", "heads", "empty_paren", "chars"), 0) | {"lost_chapters": [], "missing": [], "lost_raw": [], "lost_old": []}
    monkeypatch.setattr(mr, "judge", lambda *a: ([], nums, nums))
    d = pymupdf.open()
    d.new_page(), d.new_page()
    d.save(tmp_path / "가.pdf")
    (tmp_path / "가.md").write_text("글", encoding="utf-8")
    out = mb.prepare(tmp_path / "결과")
    mb.work_raw(out, "가.md").parent.mkdir(parents=True, exist_ok=True)
    page_store.save(mb.work_raw(out, "가.md"), pages, {"source": "가.pdf", "total_pages": 2})
    go = lambda: mb.improve_one(tmp_path, tmp_path, out, "가.md", "가.pdf", mc.REMAKE)
    assert go()["판정"] == "합격" and go()["빈 쪽으로 넘긴 쪽"] == "2"
    (out / "_책정보").mkdir()
    (out / "_책정보" / "가.txt").write_text(book("차례:", "1장 가"), encoding="utf-8")
    assert go()["판정"] == mc.ASK and "차례를 읽지 못함" in go()["까닭"]


def test_new_md_keeps_old_file_style():
    text = "가" + NL + "나" + NL
    assert mc.to_bytes(text, {"bom": True, "crlf": True}) == "\ufeff가\r\n나\r\n".encode("utf-8")
    assert mc.to_bytes(text, {"bom": False, "crlf": False}) == text.encode("utf-8")


def test_draft_info_file_reads_back_as_same_toc(tmp_path):
    import reprocess_book as rb
    md = book("# 차례", "", "- 1장 리더", "  - 매뉴얼 30", "", "[p.1]", "글")
    mb.write_draft(tmp_path, "책", md, "책.pdf", [])
    got = rb.read_book_info(mb.work_draft(tmp_path, "책"))["toc"]
    assert [(e["level"], e["title"], e["page"]) for e in got] == [(1, "1장 리더", None), (2, "매뉴얼 30", None)]


def test_pdf_with_text_is_spaced_from_its_text_without_reading_pictures(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core import page_store, pdf_text_layer as tl

    def never(*a, **k):
        raise AssertionError("그림을 다시 읽음")
    line = "그는 허름한 셋방에서 우리나라 책을 읽었다."
    md = book("[p.1]", "그는 허름한셋방에서 우리 나라 책을 읽었다.", "")
    monkeypatch.setattr(mb.mp, "available", lambda: True)
    monkeypatch.setattr(mb.mp, "read_pages", never)
    monkeypatch.setattr(mb.mc, "layer", lambda pdf: (True, 0))
    monkeypatch.setattr(tl, "analyze", lambda pdf, repair: never() if repair else SimpleNamespace(pages=[line], garbled_pages=[]))
    assert line in mb.correct(tmp_path, "책.md", tmp_path / "책.pdf", md)[0]          # 저장해 둔 글이 없으면 PDF 에서
    mb.work_raw(tmp_path, "책.md").parent.mkdir(parents=True, exist_ok=True)
    page_store.save(mb.work_raw(tmp_path, "책.md"), [page(1, line)], {"notes": [mr.LAYER_NOTE]})
    monkeypatch.setattr(tl, "analyze", never)
    new, row, why = mb.correct(tmp_path, "책.md", tmp_path / "책.pdf", md)
    assert line in new and row["교정"] == mb.BORN and row["고친 글자"] == 0 and not why


def test_start_bat_is_crlf_ascii_and_ui_builds_commands():
    import md_batch_ui as ui
    raw = (ENGINE.parent / "START_MD개선.bat").read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") and not raw.startswith(b"\xef\xbb\xbf")
    raw.decode("ascii")
    assert ui.command("AI교정", Path("C:/결과"), 권수=0)[5] == "AI교정"
    cmd = ui.command("개선", Path("C:/결과"), 권수=3, 대상="모두")
    assert "pythonw" not in cmd[0] and cmd[cmd.index("--권수") + 1] == "3" and Path(cmd[4]).exists()
    assert os.path.basename(cmd[4]) == "md_batch.py"


def test_improve_does_not_stall_after_ten_books_per_worker(tmp_path, monkeypatch):
    """max_tasks_per_child 를 쓰면 일꾼이 저마다 정한 수를 채운 순간 조용히 멈춘다(파이썬 3.12 결함) — 75권이 50권에서 섰다(2026-12-27)."""
    import threading
    for d in ("md", "pdf", "out"):
        (tmp_path / d).mkdir()
    books = [{"MD": f"없는책{i}.md", "PDF": f"없는책{i}.pdf", "갈래": mb.mc.REMAKE, "예상 분": "1"} for i in range(11)]
    monkeypatch.setattr(mb, "load_settings", lambda out: {"md_dir": str(tmp_path / "md"), "pdf_dir": str(tmp_path / "pdf")})
    monkeypatch.setattr(mb, "pick", lambda *a: books)
    monkeypatch.setattr(mb.mp, "available", lambda: True)
    run = threading.Thread(target=mb.improve, args=(tmp_path / "out", 0), daemon=True)
    run.start()
    run.join(90)                                        # 끝나면 바로 빠져나온다
    assert not run.is_alive() and len(mb.read_csv(tmp_path / "out" / mb.LOG)) == 11


def test_replace_cleans_up_work_files_and_empty_dirs_but_preserves_uploads_and_failed_books(tmp_path, monkeypatch):
    out, src, uploads = mb.prepare(tmp_path / "결과"), tmp_path / "책", tmp_path / "uploads"
    uploads.mkdir()
    orig_raw = uploads / "가_쪽원문.json"
    orig_raw.write_text("원본 판독", encoding="utf-8")
    monkeypatch.setattr(mb, "UPLOADS", uploads)
    (out / "_책정보").mkdir()
    user_info = out / "_책정보" / "가.txt"
    user_info.write_text("책: 가", encoding="utf-8")

    # 1) 하위 폴더 책(성공) + 실패할 책
    sub_rel, fail_rel = "하위/가.md", "나.md"
    for rel in (sub_rel, fail_rel):
        old_p = src / rel
        old_p.parent.mkdir(parents=True, exist_ok=True)
        old_p.write_text("옛 " + rel, encoding="utf-8")
        for p, t in (
            (mb.work_md(out, rel), "새 " + rel),
            (mb.work_raw(out, rel), "{}"),
            (mb.work_proof(out, rel), "{}"),
            (mb.work_draft(out, rel), "초안"),
        ):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(t, encoding="utf-8")
        mb.append_csv(out / mb.LOG, mb.LOG_COLS, log_row(src, rel, "합격", old_p, mb.work_md(out, rel)))

    def fake_swap(old, new, old_sha, new_sha, stage):
        if old.name == "나.md":
            raise md_swap.SwapError("테스트 실패")
        return {"bin": "bin", "copy": "copy"}

    monkeypatch.setattr(md_swap, "swap", fake_swap)
    monkeypatch.setattr(mb.Path, "home", staticmethod(lambda: tmp_path))
    assert mb.replace(out, [sub_rel, fail_rel], tmp_path) == 1

    # 성공한 책의 작업 파일과 빈 하위 폴더는 삭제됨
    for p in (mb.work_md(out, sub_rel), mb.work_raw(out, sub_rel), mb.work_proof(out, sub_rel), mb.work_draft(out, sub_rel)):
        assert not p.exists()
    assert not (out / mb.WORK_DIR / "하위").exists()
    # 실패한 책의 작업 파일은 유지됨
    for p in (mb.work_md(out, fail_rel), mb.work_raw(out, fail_rel), mb.work_proof(out, fail_rel), mb.work_draft(out, fail_rel)):
        assert p.exists()
    # 원본 uploads, _책정보, CSV 기록 유지
    assert orig_raw.exists() and user_info.exists() and (out / mb.LOG).exists() and (out / mb.SWAPS).exists()

    # 2) 마지막 책을 main(["교체", ...]) 로 교체하면 _교체할책.txt 와 빈 _작업중/ 도 삭제됨
    monkeypatch.setattr(md_swap, "swap", lambda *a, **k: {"bin": "bin", "copy": "copy"})
    listing = out / mb.WORK_DIR / "_교체할책.txt"
    listing.write_text(fail_rel + NL, encoding="utf-8")
    assert mb.main(["교체", "--out", str(out), "--목록", str(listing)]) == 0
    assert not listing.exists() and not (out / mb.WORK_DIR).exists()
    assert orig_raw.exists() and user_info.exists() and (out / mb.LOG).exists() and (out / mb.SWAPS).exists()


def test_replace_keeps_swap_success_when_temp_file_unlink_fails(tmp_path, monkeypatch):
    out, src = mb.prepare(tmp_path / "결과"), tmp_path / "책"
    src.mkdir()
    old_p = src / "가.md"
    old_p.write_text("옛", encoding="utf-8")
    new_p = mb.work_md(out, "가.md")
    new_p.parent.mkdir(parents=True, exist_ok=True)
    new_p.write_text("새", encoding="utf-8")
    mb.append_csv(out / mb.LOG, mb.LOG_COLS, log_row(src, "가.md", "합격", old_p, new_p))
    monkeypatch.setattr(md_swap, "swap", lambda *a, **k: {"bin": "bin", "copy": "copy"})

    orig_unlink = Path.unlink

    def locked_unlink(self, missing_ok=False):
        if self == new_p:
            raise PermissionError("열려 있음")
        return orig_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked_unlink)
    assert mb.replace(out, ["가.md"], tmp_path) == 0
    assert mb.read_csv(out / mb.SWAPS)[-1]["결과"] == "교체"
    assert new_p.exists()


def test_migrate_legacy_consolidates_old_folders_into_work_dir(tmp_path):
    out = tmp_path / "결과"
    legacy_files = {
        out / "새MD" / "가.md": "새md",
        out / "_판독" / "가.json": "raw",
        out / "_판독" / "가.교정.json": "proof",
        out / "_책정보_초안" / "가.txt": "draft",
    }
    for p, content in legacy_files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    moved = mb.migrate_legacy(out)
    assert moved == 4
    assert mb.work_md(out, "가.md").read_text(encoding="utf-8") == "새md"
    assert mb.work_raw(out, "가.md").read_text(encoding="utf-8") == "raw"
    assert mb.work_proof(out, "가.md").read_text(encoding="utf-8") == "proof"
    assert mb.work_draft(out, "가.md").read_text(encoding="utf-8") == "draft"
    for name in ("새MD", "_판독", "_책정보_초안"):
        assert not (out / name).exists()
