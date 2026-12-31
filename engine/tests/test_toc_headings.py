"""차례 기준 장·절 정비(toc_headings) — 정제(iter_clean) 연결·줄 잇기 보호·MD/TXT 저장.

toc_headings.py 는 02_MyOCR(engine/toc_headings.py)와 바이트 그대로 같은 파일이다. 모듈 자체 단위 테스트는
02_MyOCR tests/test_book_layout.py 에 있고, 여기서는 01 정제 경로에 붙인 부분을 본다.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import config, postprocessor, text_cleaner, toc_headings
from core.types import OutputFormat

_BODY = ("경영자는 조직의 성과를 책임지는 사람이며 그 성과는 조직 바깥에서 고객에 의해 판정되므로 "
         "내부의 노력만으로는 충분하다고 말할 수 없다.")
_TOC = ("차례\n·머리말/3\n제1장 새로운 경영 패러다임\n1.경영은 기업경영이다 7\n2.단 하나의 올바른 조직\n9\n"
        "제2장 전략\n1.감소하는 출산율 11\n2.소득분포 13\n·감사의말/15")


def _book():
    pages = ["표지", _TOC, "머리말\n" + _BODY, _BODY, "제1장 새로운 경영 패러다임\n" + _BODY,
             "1.경영은 기업경영이다\n" + _BODY, _BODY, "2.단 하나의 올바른 조직\n" + _BODY, _BODY,
             "1.감소하는 출산율\n" + _BODY, _BODY, "2.소득분포\n" + _BODY, _BODY, "감사의말\n" + _BODY]
    return pages + [_BODY] * 20


def _clean(pages, report):
    g = text_cleaner.iter_clean(pages, local=True, report_out=report)
    try:
        while True:
            next(g)
    except StopIteration as s:
        return s.value


def test_iter_clean_marks_toc_headings(monkeypatch):
    monkeypatch.setattr(config, "get_local_cleanup_engine", lambda: "rules")
    rep: dict = {}
    out = _clean(_book(), rep)
    # 제목도 본문과 같은 띄어쓰기(R-17) — 차례 목록과 본문 제목이 같은 글자(2026-10-24).
    # 책이 붙여 쓴 복합명사 '기업경영' 은 띄우지 않는다(2026-11-11 — 명사+명사 사이는 넣지 않음)
    assert [e["title"] for e in rep["toc_entries"]][:3] == ["머리말", "제1장 새로운 경영 패러다임", "1.경영은 기업경영이다"]
    # 본문에 '제2장 전략' 줄이 없다 — 그 장의 첫 절 앞에 넣는다(추정 1)
    assert rep["toc_note"].startswith("차례 8항목 중 7개를 본문 제목으로 정비(+못 찾은 장 제목 1개")
    lines = out.split("\n")
    for h in ("# 머리말", "# 제1장 새로운 경영 패러다임", "## 1.경영은 기업경영이다", "## 2.단 하나의 올바른 조직",
              "# 제2장 전략", "## 1.감소하는 출산율", "# 감사의말"):
        i = lines.index(h)                                   # 제목 줄이 본문에 붙지 않았다
        assert lines[i - 1] == "" and lines[i + 1] == ""     # 앞뒤 빈 줄
    assert "·머리말/3" not in out                            # 차례 쪽은 본문에서 빠진다(MD 맨 앞 목록으로)


def test_table_token_above_heading_is_not_swallowed():
    # 제목 바로 위 표 자리 표지 줄이 제목 조각으로 묶여 지워졌다 — 그 표·그림이 결과 끝에 붙었다
    # (현직자를위한무역실무 199쪽 '⟨TABLE:199-1⟩' / '3.수입보험도 있습니다.', 132개 중 6개, 2026-11-16)
    entries = [{"level": 1, "title": "3.수입보험도 있습니다", "page": None}]
    page = "앞 문단이 여기서 끝난다.\n\n⟨TABLE:199-1⟩\n3.수입보험도 있습니다.\n" + _BODY
    out = text_cleaner.mark_headings([page], entries, [], {})[0]
    assert "⟨TABLE:199-1⟩" in out.split("\n") and "# 3.수입보험도 있습니다" in out.split("\n"), out
    assert "표표" not in out                                   # 보호용 덧글은 남지 않는다
    # 그대로 둬야 하는 예: 표지가 없는 쪽은 toc_headings 결과와 같다
    plain = ["3.수입보험도 있습니다.\n" + _BODY]
    assert text_cleaner.mark_headings(plain, entries, [], {}) == toc_headings.mark_headings(plain, entries, [], {})


def test_iter_clean_without_toc_unchanged(monkeypatch):
    monkeypatch.setattr(config, "get_local_cleanup_engine", lambda: "rules")
    rep: dict = {}
    out = _clean([_BODY] * 5, rep)
    assert "#" not in out and rep["toc_entries"] == [] and "차례를 찾지 못해" in rep["toc_note"]


def test_join_broken_lines_keeps_heading_line():
    long = "가" * 40
    assert postprocessor.join_broken_lines(f"# 제1장 시작하며 이야기를 풀어 간다\n{long}") == \
        f"# 제1장 시작하며 이야기를 풀어 간다\n{long}"


def test_pagebreak_before_heading_keeps_paragraph():
    out = text_cleaner.post_process_pagebreaks("끝나지 않은 문장의\n⟨PAGEBREAK⟩\n# 제2장 전략")
    assert out == "끝나지 않은 문장의\n\n# 제2장 전략"


def test_structured_text_md_and_txt():
    """저장 형식이 md 면 맨 앞 차례 목록 + '#' 제목, txt 면 같은 글에서 '#'·목록 기호만 뺀다."""
    import ocr_gradio
    entries = [{"level": 1, "title": "제1장 시작", "page": None}, {"level": 2, "title": "1.첫 절", "page": 3}]
    body = "# 제1장 시작\n\n## 1.첫 절\n\n본문 문장이다.\n"
    rep = {"toc_entries": entries, "toc_note": "차례 2항목 중 2개"}
    logs: list[str] = []
    main, md_pair = ocr_gradio._structured_texts(body, rep, OutputFormat.MD, logs)
    assert main == md_pair and main.startswith("# 차례\n\n- 제1장 시작\n  - 1.첫 절\n\n# 제1장 시작")
    # txt(+md 짝): 주 결과는 '#'·목록 기호 없는 글, .md 짝은 MD 서식
    txt, md = ocr_gradio._structured_texts(body, rep, OutputFormat.TXT, [])
    assert txt.startswith("차례\n\n제1장 시작\n  1.첫 절\n\n제1장 시작\n\n1.첫 절\n\n본문") and "#" not in txt
    assert md == md_pair
    assert logs == ["  📑 차례 2항목 중 2개"]
    # 차례가 없으면 정제본 그대로
    assert ocr_gradio._structured_texts("본문\n", {"toc_entries": []}, OutputFormat.TXT, []) == ("본문\n", "본문\n")


def test_toc_prepass_reads_raw_lines_before_page_join(monkeypatch):
    """쪽 교정의 줄 잇기가 차례 줄을 한 줄로 붙이기 전(raw_text)에서 차례를 읽는다(1분의사결정 실측)."""
    import ocr_gradio
    from core.types import OCREngine, PageResult
    monkeypatch.setattr(config, "get_local_cleanup_engine", lambda: "rules")
    raws = _book()
    raws[1] = ("차 례\n머리말.9\nI. 자신의 길을 찾는다\n1. 혼돈에서 탈출한다（금요일 아침） .15\n"
               "2. 신뢰할 수 있는 방법 .27\nII. 머리를 써라\n3. 정말로 필요한 것은? .37\n"
               "4. 여러 가지 선택 가능한 방법에 대해 안다\n（금요일 저녁）-53\n5.\n끝까지 생각한다 .68")
    raws[2] = "머리말\n" + _BODY
    raws[4] = "혼돈에서 탈출한다\n（금요일 아침）\n" + _BODY            # 장 표제지 없음 · 번호표 없는 절 제목
    raws[5] = "I . 자신의 길을 찾는다 17\n" + _BODY                     # 쪽 머리글(첫 등장) — 제목이 아니다
    raws[7] = "신뢰할 수 있는 방법\n" + _BODY
    pages = [PageResult(page_num=i + 1, raw_text=r, corrected_text=" ".join(r.split("\n")),
                        engine=OCREngine.RAPIDOCR, confidence=90.0) for i, r in enumerate(raws)]
    texts, toc = ocr_gradio._toc_prepass(pages)
    titles = [e["title"] for e in toc["entries"]]
    assert "4. 여러 가지 선택 가능한 방법에 대해 안다 (금요일 저녁)" in titles and "5. 끝까지 생각한다" in titles
    assert texts[1] == ""                                              # 차례 쪽은 본문에서 비운다
    assert texts[4].startswith("# I. 자신의 길을 찾는다") and "## 1. 혼돈에서 탈출한다" in texts[4]
    assert "#" not in texts[5]                                         # 머리글 줄에는 붙지 않았다
    assert texts[3] == pages[3].corrected_text                         # 제목 없는 쪽은 교정본 그대로
    # 정제 끝까지 제목이 남는다 — 잡음 기호 제거(clean_page)가 '#' 을 지우던 것(실측: 결과에 제목 0줄)
    rep: dict = {}
    g = text_cleaner.iter_clean(texts, local=True, report_out=rep, toc=toc)
    try:
        while True:
            next(g)
    except StopIteration as s:
        out = s.value
    heads = [l for l in out.split("\n") if l.startswith("#")]
    assert "# I. 자신의 길을 찾는다" in heads and "## 1. 혼돈에서 탈출한다(금요일 아침)" in heads
    assert rep["toc_note"] == toc_headings.report(toc["entries"], toc["stats"])


def test_chapter_page_heading_survives_fuzzy_header_rule(monkeypatch):
    """장 표제지 쪽의 '# I.자신의 길을 찾는다' 가 같은 글자의 쪽 머리글('I.자신의 길을 찾는다 17')로 지워지던 것."""
    monkeypatch.setattr(config, "get_local_cleanup_engine", lambda: "rules")
    pages = ["\n# I.자신의 길을 찾는다\n"] + [f"I.자신의 길을 찾는다 {17 + 2 * k}\n{_BODY}" for k in range(8)]
    toc = {"entries": [{"level": 1, "title": "I.자신의 길을 찾는다", "page": None}], "stats": {"found": 1}}
    g = text_cleaner.iter_clean(pages, local=True, report_out={}, toc=toc)
    try:
        while True:
            next(g)
    except StopIteration as s:
        out = s.value
    assert out.startswith("# I.자신의 길을 찾는다\n\n") and "찾는다 19" not in out


def test_chapter_title_page_survives_front_matter_removal(monkeypatch):
    """부속물 삭제를 켜면 제목 한 줄뿐인 장 표제지가 '표지·제목' 쪽으로 지워졌다(1분의사결정 9번째 쪽)."""
    monkeypatch.setattr(config, "get_local_cleanup_engine", lambda: "rules")
    pages = ["표지", "책 제목", "\n# I.자신의 길을 찾는다\n", "## 1.혼돈에서 탈출한다\n\n" + _BODY] + [_BODY] * 40
    toc = {"entries": [{"level": 1, "title": "I.자신의 길을 찾는다", "page": None},
                       {"level": 2, "title": "1.혼돈에서 탈출한다", "page": 15}], "stats": {"found": 2}}
    g = text_cleaner.iter_clean(pages, drop_front_matter=True, local=True, report_out={}, toc=toc)
    try:
        while True:
            next(g)
    except StopIteration as s:
        out = s.value
    assert "# I.자신의 길을 찾는다\n\n## 1.혼돈에서 탈출한다" in out


def test_keep_headings_applies_only_to_body():
    assert text_cleaner.keep_headings(str.upper, "# 제목 a\nbody\n\n## 절 b\nmore") == "# 제목 a\n\nBODY\n\n## 절 b\n\nMORE"
    assert text_cleaner.keep_headings(str.upper, "no heading") == "NO HEADING"


def test_shared_module_identical_to_myocr():
    """02_MyOCR 과 같은 파일인지 — 한쪽만 고치면 두 프로그램 결과가 갈린다."""
    import hashlib
    mine = Path(toc_headings.__file__).read_bytes()
    ws = Path(__file__).resolve().parents[3]
    other = ws / "02_MyOCR" / "engine" / "toc_headings.py"
    if (ws / "02_MyOCR").exists():
        assert other.exists(), f"02_MyOCR/engine/toc_headings.py not found under {ws}"
    if other.exists():
        assert hashlib.md5(mine.replace(b"\r\n", b"\n")).hexdigest() == \
            hashlib.md5(other.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ── 2026-10-24 차례 품질(intent NotebookLM용 MD 구조개선 작업 2) ──────────────────────
def test_label_only_toc_row_merges_with_title():
    """번호표만 따로 읽힌 장('제1장' / '다음 사회의 모습 28')은 한 항목 — 같은 단계(NextSociety 실측)."""
    toc = ("차례\n제1장\n다음 사회의 모습 28\n제2장\n새로운 인구 구조 41\n제3장\n새로운 노동력 63\n"
           "제4장\n제조업의 역설 85\n제5장\n최고경영자의 미래 101")
    entries, _ = toc_headings.extract_toc_text([toc] + [_BODY] * 20)
    assert [(e["level"], e["title"], e["page"]) for e in entries][:2] == \
        [(1, "제1장 다음 사회의 모습", 28), (1, "제2장 새로운 인구 구조", 41)]


def test_rematch_headings_after_clean():
    """줄 잇기 전 원문에서 못 찾은 차례 제목이 정제본에 따로 선 줄로 있으면 제목으로(DrivingSalesmanPowerSkill 실측).
    본문 문장 속에 같은 말이 있어도 제목으로 바꾸지 않는다."""
    entries = [{"level": 1, "title": "03 이제세일즈를해볼까", "page": 21},
               {"level": 1, "title": "04 첫실적을보장하는약속", "page": 30}]
    text = ("앞에서 말한 03 이제 세일즈를 해 볼까 라는 이야기는 길게 이어지는 본문 문장의 일부일 뿐이다.\n\n"
            "03 이제 세일즈를 해 볼까\n\n그날 나는 처음으로 고객을 만났다.\n\n"
            "# 04 첫실적을보장하는약속\n\n약속은 지켜야 한다.")
    stats = {"found": 1, "inferred": 0, "missing": ["03 이제세일즈를해볼까"]}
    out = text_cleaner.rematch_headings(text, entries, stats, respace=False)
    lines = out.split("\n")
    # 본문 줄 글자 그대로 '#' 만 붙이고, 차례 목록도 그 글자로 맞춘다(무손실)
    assert "# 03 이제 세일즈를 해 볼까" in lines and "# 04 첫실적을보장하는약속" in lines
    assert entries[0]["title"] == "03 이제 세일즈를 해 볼까"
    assert lines[0].startswith("앞에서 말한 03")
    assert out.replace("# 03 이제", "03 이제") == text
    assert stats == {"found": 2, "inferred": 0, "missing": []}


def test_rematch_headings_matches_front_of_merged_toc_row():
    """차례 OCR 이 두 항목·저자를 한 줄로 붙여 읽어도('다이렉트경영 마이클델', CEO의책꽃이) 본문에 따로 선
    앞부분 줄을 제목으로. 짧은 줄(6자 미만·항목의 40% 미만)은 아니다."""
    entries = [{"level": 1, "title": "다이렉트경영 마이클델", "page": 40},
               {"level": 1, "title": "나의 인생과 일 헨리 포드 그리고 자동차 왕국의 탄생 이야기", "page": 50}]
    text = "그림6.3 다이렉트 경영\n\n앞 이야기.\n\n다이렉트 경영\n\n델은 직접 판다.\n\n나의 인생\n\n포드는 차를 만들었다."
    st = {"found": 0, "inferred": 0, "missing": [e["title"] for e in entries]}
    out = text_cleaner.rematch_headings(text, entries, st, respace=False)
    assert "# 다이렉트 경영" in out.split("\n") and "# 나의 인생" not in out
    assert st["found"] == 1


_P = "그날 아침 그녀는 택시 안에서 음악을 들으며 오래도록 창밖을 바라보았다."


def test_infer_chapters_marks_numbered_chapter_lines():
    """차례가 없는 책 — 본문의 장 번호표 줄(CHAPTER N, 1Q84 실측)을 번호 순서대로 제목으로. 글자는 그대로."""
    text = "\n\n".join(["머리 이야기다.", "CHAPTER 1", _P, "CHAPTER 2", _P, "CHAPTER 3", _P])
    out, entries = text_cleaner.infer_chapters(text)
    assert [e["title"] for e in entries] == ["CHAPTER 1", "CHAPTER 2", "CHAPTER 3"]
    assert all(e["level"] == 1 for e in entries)
    assert "# CHAPTER 2" in out.split("\n") and out.replace("# CHAPTER", "CHAPTER") == text


def test_infer_chapters_skips_sentences_toc_remnant_and_repeats():
    """'제1장을 시작하며'(문장)·'제3장 삶을 단순화하라·56'(차례 잔재)·같은 번호 반복은 제목이 아니다
    (GameTheory·FocalPoint·IDEAHACKS49 실측)."""
    text = "\n\n".join(["제3장 삶을 단순화하라·56", "제1장 집중의 힘", "제1장을 시작하며", _P,
                        "제1장 집중의 힘", _P, "제2장 목표를 세워라", _P, "제3장 삶을 단순화하라", _P])
    out, entries = text_cleaner.infer_chapters(text)
    assert [e["title"] for e in entries] == ["제1장 집중의 힘", "제2장 목표를 세워라", "제3장 삶을 단순화하라"]
    lines = out.split("\n")
    assert lines[0] == "제3장 삶을 단순화하라·56" and lines[2] == "# 제1장 집중의 힘" and "제1장을 시작하며" in lines
    assert lines.count("# 제1장 집중의 힘") == 1


def test_infer_chapters_parts_and_too_few():
    """부가 있으면 부 1단계·장 2단계. 장 번호가 3개 미만이면 추정하지 않는다(일반 글의 우연한 '1장')."""
    text = "\n\n".join(["1부", "1장 정렬의 중요성", _P, "2장 경제적 가치", _P, "2부", "3장 내부 조직", _P])
    out, entries = text_cleaner.infer_chapters(text)
    assert [(e["level"], e["title"]) for e in entries] == \
        [(1, "1부"), (2, "1장 정렬의 중요성"), (2, "2장 경제적 가치"), (1, "2부"), (2, "3장 내부 조직")]
    few = "\n\n".join(["1장 처음", _P, "2장 다음", _P])
    assert text_cleaner.infer_chapters(few) == (few, [])


def test_infer_chapters_book_parts_gap_and_parts_only():
    """'BOOK 1 APRIL-JUNE' 은 부(1Q84), OCR 이 한 장을 못 읽어 번호가 하나 건너뛰어도 잇는다(IDEAHACKS49 2장),
    장 줄이 없어도 부가 3개 이상이면 부로 나눈다(Alignment 1부~4부)."""
    text = "\n\n".join(["BOOK 1 APRIL-JUNE", "1장_정보Hack", _P, "3장_정리 Hack", _P, "4장_오감Hack", _P,
                        "BOOK 2 JULY", "CHAPTER 1", _P])
    _, entries = text_cleaner.infer_chapters(text)
    assert [(e["level"], e["title"]) for e in entries] == \
        [(1, "BOOK 1 APRIL-JUNE"), (2, "1장_정보Hack"), (2, "3장_정리 Hack"), (2, "4장_오감Hack"),
         (1, "BOOK 2 JULY"), (2, "CHAPTER 1")]
    # 권 표시 없이 권마다 1장부터(성경) — 장을 3개 넘게 찾은 뒤 1장이면 다시 센다
    bible = "\n\n".join([f"제 {n} 장\n\n{_P}" for n in (1, 2, 3, 4, 1, 2, 3)])
    assert len(text_cleaner.infer_chapters(bible)[1]) == 7
    parts = "\n\n".join(["1부", _P, "2부", _P, "CHAPTER9", _P, "3부", _P, "4부", _P, "2장 주석의 소제목", _P])
    assert [e["title"] for e in text_cleaner.infer_chapters(parts)[1]] == ["1부", "2부", "3부", "4부"]


def test_infer_chapters_takes_title_from_next_line_after_bare_label():
    """번호표만 따로 선 줄('1장')은 다음 줄의 짧은 제목을 붙여 '# 1장 수축사회의 시작'으로(수축사회·마케팅리스타트
    2026-12-13 실측 — 17권이 '# 1장'만 남고 제목이 본문에 묻혔다). 쪽 표지는 건너뛰고 제자리에 둔다.
    두 줄로 갈린 제목('…행복하게' / '하는 거라고?')·아주 짧은 첫 줄('고객' / '리스타티!')은 둘째 줄까지."""
    text = "\n\n".join(["1부", "고객", "리스타티!",
                        "1장", "마케팅, 고객을 행복하게", "하는 거라고?", "고속도로 휴게소, 목적지로 진화하다", _P,
                        "2장", "[p.13]", "수축사회의 5가지 특징", _P,
                        "3장", "온전한 나라는 없다", "미국:패권이 위험하다", _P,
                        "2부", "기업", "4장", "각설하고,", _P, "3부", _P])
    out, entries = text_cleaner.infer_chapters(text)
    assert [e["title"] for e in entries] == [
        "1부 고객 리스타티!", "1장 마케팅, 고객을 행복하게 하는 거라고?", "2장 수축사회의 5가지 특징",
        "3장 온전한 나라는 없다", "2부 기업", "4장", "3부"]
    lines = [l for l in out.split("\n") if l]
    assert lines[:3] == ["# 1부 고객 리스타티!", "## 1장 마케팅, 고객을 행복하게 하는 거라고?",
                         "고속도로 휴게소, 목적지로 진화하다"]
    assert "[p.13]" in lines and "수축사회의 5가지 특징" not in lines      # 쪽 표지는 남고 제목 줄은 옮겨 감
    assert "미국:패권이 위험하다" in lines and "각설하고," in lines         # 절 제목·문장 조각은 그대로


def test_infer_chapters_keeps_quote_and_sentence_after_label():
    """그대로 둬야 하는 예 — 번호표 뒤 인용문(FocalPoint)·문장·다른 번호표는 제목에 붙이지 않는다."""
    text = "\n\n".join(["제1장", "“목표가 없으면 아무것도 없다”", _P, "제2장", "그는 말했다.", _P,
                        "제3장", "제4장", _P])
    out, entries = text_cleaner.infer_chapters(text)
    assert [e["title"] for e in entries] == ["제1장", "제2장", "제3장", "제4장"]
    assert "“목표가 없으면 아무것도 없다”" in out.split("\n") and "그는 말했다." in out.split("\n")


def test_unnumbered_toc_drops_chapter_titles_when_numbers_restart_per_part():
    """부마다 장 번호가 1부터 다시 시작하면 '장1' 이 어느 부의 1장인지 모른다 — 장 제목은 쓰지 않는다
    (2부 1장에 1부 1장 제목이 붙는 것을 막는다, Gemini 검토 2026-12-13). 부 제목은 쓴다."""
    toc = "차례\n1부 시작\n1장 서막\n2장 출발\n2부 전개\n1장 갈등의 시작\n2장 전환점\n3부 끝\n1장 마무리"
    assert text_cleaner.unnumbered_toc_titles([toc] + [_BODY] * 20) == {
        "부1": "1부 시작", "부2": "2부 전개", "부3": "3부 끝"}


def test_unnumbered_toc_keeps_chapters_when_body_start_repeats_chapter_one():
    """차례 다음 쪽(본문 첫 쪽)의 '제1장' 이 같은 번호로 다시 나와도 부가 바뀌지 않았으면 다시 시작이 아니다 —
    거기서 차례 읽기를 멈춘다(FocalPoint p17~18, 첫 수정이 장 제목을 모두 버린 회귀 2026-12-13)."""
    toc = "차례\n제1장 습관\n제2장 핵심을찾아집중하라·41\n제3장 삶을단순화하라·56"
    body = "제1장\n제1장습관이 운명을결정한다I9\n짧은 줄"
    got = text_cleaner.unnumbered_toc_titles([toc, body] + [_BODY] * 20)
    assert got["장1"] == "제1장 습관" and got["장2"] == "제2장 핵심을찾아집중하라" and len(got) == 3


def test_unnumbered_toc_reads_title_after_label_with_only_punctuation():
    """'1장.' 처럼 번호표 뒤에 구두점만 있으면 다음 줄이 제목이다(Gemini 검토 2026-12-13)."""
    toc = "차례\n1장.\n창의적인 갈등\n2장.\n성장의 조건\n3장.\n결정의 기술"
    assert text_cleaner.unnumbered_toc_titles([toc] + [_BODY] * 20) == {
        "장1": "1장. 창의적인 갈등", "장2": "2장. 성장의 조건", "장3": "3장. 결정의 기술"}


def test_unnumbered_toc_keeps_number_of_label_only_line():
    """'Chapter 1' 의 1 은 장 번호다 — 쪽번호로 보고 지우면 'Chapter 원만한…' 이 된다(끌리는사람은품격이다르다·
    시장중심의경영 회귀 2026-12-13). 번호표 뒤의 쪽번호만 지운다('1장 · 15')."""
    toc = "차례\nChapter 1\n원만한 인간관계\nChapter 2\n표정을 읽어라\nChapter 3\n본질을 파악하라"
    got = text_cleaner.unnumbered_toc_titles([toc] + [_BODY] * 20)
    assert got["장1"] == "Chapter 1 원만한 인간관계" and got["장3"] == "Chapter 3 본질을 파악하라"
    toc2 = "차례\n1장 · 15\n창의적인 갈등\n2장 · 31\n성장의 조건\n3장 · 47\n결정의 기술"
    assert text_cleaner.unnumbered_toc_titles([toc2] + [_BODY] * 20)["장2"] == "2장 성장의 조건"


def test_unnumbered_toc_title_stops_at_page_marks_and_numbered_sections():
    """F: 시험 실행 실측(2026-12-13): '>>> 7' 쪽 표시(끌리는사람은품격이다르다), 따로 선 쪽번호 줄 '77'
    (시장중심의경영), 번호가 붙은 절 '8영업 업무에…'(마음을흔드는영업의법칙)는 제목이 아니다."""
    toc = ("차례\nChapter 1\n원만한 인간관계는 성공의 지름길이다\n>>> 7\n인간의 본질을 파악해야 한다\n"
           "Chapter 2\n지식 프로세스\n77\nChapter 3\n모든 것은 마음에 달렸다\n8영업 업무에 임하는 자세")
    got = text_cleaner.unnumbered_toc_titles([toc] + [_BODY] * 20)
    assert got == {"장1": "Chapter 1 원만한 인간관계는 성공의 지름길이다", "장2": "Chapter 2 지식 프로세스",
                   "장3": "Chapter 3 모든 것은 마음에 달렸다"}
    # 쪽번호가 앞에 붙은 제목 줄 '65/혁신경영'(경영바이블) — 번호만 떼고 제목으로
    bible = "Contents\n3장\n65/혁신경영\n변화의리더|혁신 실험\n4장\n93 /경영의책임\n5장 지식사회/121"
    got = text_cleaner.unnumbered_toc_titles([bible] + [_BODY] * 20)
    assert got["장3"].startswith("3장 혁신경영") and got["장4"].startswith("4장 경영의책임")
    assert got["장5"] == "5장 지식사회"                        # 끝 '/121' 은 쪽번호
    # 번호표 다음 줄이 같은 번호를 한 번 더 찍음 'PART 4' / '4 고객의 꿈속까지'(영업은배반하지않는다)
    part = "차례\nPART 1\n이기려는 자가 이긴다\nPART 2\n승부는 길목에\nPART 4\n4 고객의 꿈속까지\nPART 5\n5\n한술 더 떠라"
    got = text_cleaner.unnumbered_toc_titles([part] + [_BODY] * 20)
    assert got["부4"] == "PART 4 고객의 꿈속까지" and got["부5"] == "PART 5 한술 더 떠라"


def test_unnumbered_toc_keeps_short_last_page_with_label():
    """여러 쪽 차례의 마지막 쪽이 두 줄뿐이어도 장 번호표가 있으면 잇는다(Gemini 검토 2026-12-13)."""
    pages = ["차례\n1장 첫째\n2장 둘째\n3장 셋째\n4장 넷째", "5장\n다섯째"]
    assert text_cleaner.unnumbered_toc_titles(pages + [_BODY] * 20)["장5"] == "5장 다섯째"


def test_unnumbered_toc_titles_read_chapter_titles_without_page_numbers():
    """쪽번호 없는 차례 쪽 — 장·부 제목만 읽는다(사소한결정이회사를바꾼다 p7·홀라크라시 p12, 2026-12-13 실측).
    번호표와 제목이 붙어 읽힌 줄('1장창의적인갈등')·번호표만 선 줄 뒤 두 줄 제목('1부' / '흘라크라시란' / '무엇인가')."""
    short = "차례\n들어가며오직그순간\n1장창의적인갈등\n2장사회적자본이 조직을바꾼다\n3장생각하는일은육체노동이다\n마치며"
    assert text_cleaner.unnumbered_toc_titles(["표지", short] + [_BODY] * 20) == {
        "장1": "1장창의적인갈등", "장2": "2장사회적자본이 조직을바꾼다", "장3": "3장생각하는일은육체노동이다"}
    # 차례가 네 쪽에 걸침(p12~15) — 짧은 줄로만 된 다음 쪽은 이어 읽는다. 본문 쪽에서 멈춘다
    holo = ["목차\n감수의글\n1부\n흘라크라시란\n무엇인가\n1.스스로진화하는 조직\n\"굶주림보다 소화불량\"",
            "HOLACRACY\n2부\n흘라크라시는어떻게\n조직을\n변화시키는가\n4.스스로 진화하는 힘",
            "목차\n3부\n흘라크라시\n실천\n가이드\n8.자주 제기되는 질문들"]
    assert text_cleaner.unnumbered_toc_titles(holo + [_BODY, "4부\n본문 쪽 뒤\n잡음"] + [_BODY] * 20) == {
        "부1": "1부 흘라크라시란 무엇인가", "부2": "2부 흘라크라시는어떻게 조직을 변화시키는가",
        "부3": "3부 흘라크라시 실천 가이드"}
    # 절 설명 줄이 길어 평균이 25자를 넘는 다음 차례 쪽도 번호표만 선 줄이 있으면 잇는다(아메바경영 p11~12)
    desc = "회사이익을훼손시키는이해관계대립리더는공정한심판이되어야"
    ameba = ["차례\n1장\n모든 직원이 회사의 주역이다\n1.아메바 경영의 탄생\n" + desc + "\n2장\n경영에는철학이있어야 한다",
             "3장\n아메바조직만들기\n1.소집단으로쪼개고\n" + desc + "\n" + desc + "\n2.시장에 유연하게"]
    assert list(text_cleaner.unnumbered_toc_titles(ameba + [_BODY] * 20).values()) == [
        "1장 모든 직원이 회사의 주역이다", "2장 경영에는철학이있어야 한다", "3장 아메바조직만들기"]
    # 장마다 인용문이 딸린 차례(FocalPoint p18) — 쪽번호('19'·'·41'·OCR 'I9')는 떼고, 쪽번호 줄에서 제목이 끝난다
    focal = ("차례\n옮긴이의글\n제1장\n습관이운명을결정한다19\n모든 위대한 사람과 성공한 사람은 그들의 능력을\n"
             "제2장핵심을찾아집중하라·41\n성공의 첫번째 요건은 육체적 에너지를 낭비하지 않는\n"
             "제3장삶을단순화하라·56\n일을복잡하게 만드는 것은단순한일이지만\n제4장 나로부터 출발하라 I9")
    focal2 = ("제5장자신을위한계획을수립하라100\n당신의인생에 있어제한된 목표에모든에너지를 집중하는 것보다\n"
              "더 많은 힘을 부가할수 있는 것은아무것도 없다.-니도큐베인\n제6장항상자신을위해일하라·118")
    assert text_cleaner.unnumbered_toc_titles([focal, focal2] + [_BODY] * 20) == {
        "장1": "제1장 습관이운명을결정한다", "장2": "제2장핵심을찾아집중하라", "장3": "제3장삶을단순화하라",
        "장4": "제4장 나로부터 출발하라", "장5": "제5장자신을위한계획을수립하라", "장6": "제6장항상자신을위해일하라"}
    # 차례 제목이 없는 쪽·장이 3개 미만이면 읽지 않는다(본문의 우연한 '1장')
    assert text_cleaner.unnumbered_toc_titles(["1장 처음\n2장 다음\n3장 끝"] + [_BODY] * 20) == {}
    assert text_cleaner.unnumbered_toc_titles(["차례\n1장 처음\n2장 다음"] + [_BODY] * 20) == {}


def test_infer_chapters_uses_unnumbered_toc_title_for_bare_label():
    """본문은 '1장' / '창의적인' / '갈등 …(본문이 붙음)' — 차례 제목이 있으면 그것을 쓴다(띄어쓰기는 본문 줄로 맞춘다)."""
    toc = {"장1": "1장창의적인갈등", "장2": "2장사회적자본이 조직을바꾼다", "장3": "3장 생각하는 일은 육체노동이다"}
    text = "\n\n".join(["1장", "창의적인", "갈등 \"사람들은 오디션에는 대비하면서 왜 일터의 갈등에는 대비하지 않는가\"",
                        "2장", "사회적 자본이 조직을 바꾼다", _P, "3장", _P])
    out, entries = text_cleaner.infer_chapters(text, toc)
    assert [e["title"] for e in entries] == ["1장 창의적인 갈등", "2장 사회적 자본이 조직을 바꾼다",
                                             "3장 생각하는 일은 육체노동이다"]
    lines = [l for l in out.split("\n") if l]
    assert lines[:2] == ["# 1장 창의적인 갈등", "창의적인"]        # 본문 글자는 지우지 않는다(차례 글자만 씀)
    assert "사회적 자본이 조직을 바꾼다" not in lines              # 차례와 같은 다음 줄은 제목으로 옮겨 감


def test_iter_clean_infers_chapters_without_toc(monkeypatch):
    """차례를 못 찾은 책도 정제 결과에 장 제목·맨 앞 목록용 항목이 생기고, 보고는 '추정'이라고 밝힌다."""
    monkeypatch.setattr(config, "get_local_cleanup_engine", lambda: "rules")
    rep: dict = {}
    names = ["경영의 원칙", "고객의 발견", "혁신의 조건", "성과의 측정"]
    pages = [f"제{i}장 {n}\n" + _BODY for i, n in enumerate(names, 1)] + [_BODY] * 6
    out = _clean(pages, rep)
    assert [e["title"] for e in rep["toc_entries"]][:2] == ["제1장 경영의 원칙", "제2장 고객의 발견"]
    assert "# 제1장 경영의 원칙" in out.split("\n")
    assert "본문에서 장 제목 4개를 추정" in rep["toc_note"]


def test_rematch_headings_never_drops_or_duplicates_lines():
    """정제본 다시 찾기는 줄을 지우거나 이미 있는 제목을 또 넣지 않는다(NextSociety '피터 드러커' 줄 소실 회귀)."""
    entries = [{"level": 1, "title": "책머리에", "page": 9},
               {"level": 1, "title": "제4부 변화하는 세계 경제", "page": 290},
               {"level": 2, "title": "제1장 대규모 조직의 등장", "page": 297}]
    text = ("# 책머리에\n\n피터 드러커\n\n본문 문장이다.\n\n# 제4부 변화하는 세계 경제\n\n"
            "## 제1장 대규모 조직의 등장\n\n조직은 커졌다.")
    out = text_cleaner.rematch_headings(text, entries, {"found": 3, "inferred": 0, "missing": []}, respace=False)
    assert out == text


def test_rematch_headings_respaces_titles_and_list():
    """respace: 제목을 본문과 같은 띄어쓰기로 — 차례 목록(entries)과 본문 제목 줄이 같은 글자."""
    entries = [{"level": 1, "title": "03 이제세일즈를해볼까", "page": 21}]
    out = text_cleaner.rematch_headings("# 03 이제세일즈를해볼까\n\n본문이다.", entries,
                                        {"found": 1, "inferred": 0, "missing": []}, respace=True)
    assert entries[0]["title"] == "03 이제 세일즈를 해 볼까"
    assert "# 03 이제 세일즈를 해 볼까" in out.split("\n") and "이제세일즈" not in out


# ── 한 줄에 여러 항목이 '|'·붙은 쪽번호로 이어진 차례(마이클포터_경쟁전략 원문 사본 11~14쪽, 2026-11-06) ──
_PORTER_TOC = [
    "차례\n옮긴이의글경쟁에서이기기위한 변치않는 원칙5 개정판을내며|지금, 경쟁전략이여전히중요한이유12 "
    "머리말보다진일보한경영전략을위하여21 들어가며산업과경쟁기업을포괄적으로분석하는법25 1부\n"
    "일반적분석기법\n1장\n산업구조분석37\n"
    "경쟁강도의 구조적 결정요인39|산업구조 분석과 경쟁전략 74 |산업구조 분석과 산업의 범위 설정 77 2장\n"
    "본원적 경쟁전략80\n3가지본원적전략81|어중간한상태90|3가지본원적전략의 위험부담94\n3장\n"
    "경쟁기업 분석의 체계98\n경쟁기업 분석의 4가지 요소 101|4가지 조성요인의 통합-경쟁기업의대응수준125|"
    "경쟁기업 분석과산업 예측130|경쟁기업 정보관리 시스템의 필요성 131 4장\n시장신호135",
    "5장\n경쟁적 조치152\n산업의 불안정성-경쟁전의 유발가능성154|경쟁적조치 157|결의표명170 |중심점177"
    "정보와기밀유지의문제점179\n6장\n구매자와 공급자에대한 전략180 구매자선택180|구매전략200",
]


def test_toc_line_with_bars_and_glued_page_numbers_splits_into_entries():
    entries, _ = toc_headings.extract_toc_text(_PORTER_TOC + ["본문"] * 30)
    titles = [e["title"] for e in entries]
    assert "1부 일반적분석기법" in titles
    assert "1장 산업구조분석" in titles
    assert "경쟁강도의 구조적 결정요인" in titles
    assert "산업구조 분석과 산업의 범위 설정" in titles
    assert "2장 본원적 경쟁전략" in titles
    assert "경쟁기업 분석의 4가지 요소" in titles          # '4가지' 는 쪽번호가 아니다
    assert "중심점" in titles and "정보와기밀유지의문제점" in titles
    assert "구매자선택" in titles
    assert not any("|" in t for t in titles)
    assert not any(re.search(r"\d{2,3}\s*\S", t) for t in titles if not re.match(r"\d+[장부]", t))
    by = {e["title"]: e for e in entries}
    assert by["1부 일반적분석기법"]["level"] < by["1장 산업구조분석"]["level"] < by["경쟁강도의 구조적 결정요인"]["level"]
    assert by["경쟁강도의 구조적 결정요인"]["page"] == 39
