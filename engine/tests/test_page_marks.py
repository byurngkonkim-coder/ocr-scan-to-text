"""쪽 경계 표지 [p.N] — 정제본을 쪽별 원문과 대조해 원본 PDF 쪽을 되살린다
(intent docs/intents/2026-10-24-NotebookLM용-MD-구조개선.md, 작업 1)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import page_marks
from core.types import OutputFormat

_P1 = "경영자는 조직의 성과를 책임지는 사람이다. 그 성과는 조직 바깥에서 고객이 판정한다."
_P2 = "그러므로 내부의 노력만으로는 충분하다고 말할 수 없다. 시장이 마지막 심판이기 때문이다."
_P3 = "지식 근로자는 생산 수단을 머릿속에 지니고 다닌다. 이것이 새로운 사회의 바탕이다."


def _strip(text: str) -> str:
    """표지 줄을 뺀 글 — 무손실 확인용(문장 뒤에 넣은 표지는 그 자리 띄어쓰기가 줄바꿈으로 남는다)."""
    return re.sub(r'\[p\.\d+\]\n', '', text)


def test_marks_each_page_in_order_without_losing_text():
    clean = f"{_P1}\n\n{_P2}\n\n{_P3}"
    out, st = page_marks.mark_pages(clean, [(5, _P1), (6, _P2), (7, _P3)])
    assert re.findall(r'^\[p\.(\d+)\]$', out, re.M) == ["5", "6", "7"]
    assert out.startswith("[p.5]\n" + _P1)
    assert _strip(out) == clean
    assert st == {"found": 3, "missing": []}


def test_page_turning_mid_sentence_puts_mark_after_sentence_end():
    """쪽이 문장 중간에서 바뀌면 그 문장이 끝난 뒤 줄에 — 문장을 끊지 않는다."""
    a = "경영자는 조직의 성과를 책임지는 사람이다. 그 성과는 조직 바깥에서"
    b = "고객이 판정한다. 그러므로 내부의 노력만으로는 충분하다고 말할 수 없다."
    clean = "경영자는 조직의 성과를 책임지는 사람이다. 그 성과는 조직 바깥에서 고객이 판정한다. " \
            "그러므로 내부의 노력만으로는 충분하다고 말할 수 없다."
    out, _ = page_marks.mark_pages(clean, [(1, a), (2, b)])
    assert "바깥에서 고객이 판정한다.\n[p.2]\n그러므로" in out
    assert _strip(out).replace("\n", " ") == clean


def test_removed_page_is_skipped():
    """정제가 지운 쪽(표지·광고)은 표지를 넣지 않고 못 찾은 쪽으로 보고한다."""
    ad = "이 출판사의 다른 책들을 만나 보세요 경영 시리즈 전 열두 권 절찬 판매 중입니다"
    clean = f"{_P1}\n\n{_P3}"
    out, st = page_marks.mark_pages(clean, [(1, _P1), (2, ad), (3, _P3)])
    assert re.findall(r'\[p\.(\d+)\]', out) == ["1", "3"]
    assert st["missing"] == [2]


def test_spacing_and_typo_fixes_still_match():
    """정제가 띄어쓰기를 넣고 글자 한두 개를 고쳐도 같은 쪽으로 찾는다."""
    raw2 = "그러므로내부의노력만으로는충분하다고말할수없다.시장이마지막심판이기때문이다."
    clean = f"{_P1}\n\n{_P2}"
    out, st = page_marks.mark_pages(clean, [(1, _P1), (2, raw2)])
    assert st["found"] == 2 and "\n[p.2]\n" + _P2 in out


def test_mark_goes_before_heading_line():
    """쪽이 장 제목으로 시작하면 표지는 제목 앞 — 뒤에 두면 제목이 앞 쪽 것이 된다(2026-12-27 75권 가운데 45권)."""
    clean = f"{_P1}\n\n# 제2장 지식 사회\n\n{_P3}"
    out, _ = page_marks.mark_pages(clean, [(1, _P1), (2, "제2장 지식 사회\n" + _P3)])
    assert "[p.2]\n# 제2장 지식 사회\n\n" + _P3 in out


def test_mark_goes_before_heading_the_toc_rewrote():
    """차례가 고쳐 적은 제목은 원문과 글자가 달라도 그 쪽 것이다. 앞 쪽 끝의 제목은 데려오지 않는다."""
    clean = f"{_P1}\n\n# 제1부 경영의 바탕\n\n## 제2장 지식 사회의 도래\n\n{_P3}"
    out, _ = page_marks.mark_pages(clean, [(1, _P1 + "\n제1부 경영의 바탕"), (2, "제2잠지식 샤회의 도래\n" + _P3)])
    assert "# 제1부 경영의 바탕\n\n[p.2]\n## 제2장 지식 사회의 도래" in out


def test_toc_page_does_not_jump_to_the_chapter_far_away():
    """차례 쪽 글이 한참 뒤 본문 제목과 맞아 그 사이 쪽 표지가 모두 빠졌다(156쪽 가운데 98쪽)."""
    bodies = [f"{n}번째 이야기는 {w} 관한 것이다. {w} 다루는 사람은 {n * 7}가지를 먼저 살펴야 한다. " * 9
              for n, w in enumerate(("고객을", "시장을", "지식을", "성과를", "조직을", "혁신을", "시간을", "사람을"), 1)]
    title = "명성을 새롭게 하면 좋은 평판을 얻는다"
    clean = "\n\n".join(["머리말에 적어 둔 짧은 인사 글입니다.", *bodies[:6], f"## {title}", *bodies[6:]])
    pages = [(1, "머리말에 적어 둔 짧은 인사 글입니다."), (2, title + "\n조직을 바꾸는 법\n시간을 아끼는 법")]
    pages += [(n, b) for n, b in enumerate(bodies[:6], 3)] + [(9, title + "\n" + bodies[6]), (10, bodies[7])]
    out, _ = page_marks.mark_pages(clean, pages)
    assert re.findall(r'^\[p\.(\d+)\]$', out, re.M) == ["1", "3", "4", "5", "6", "7", "8", "9", "10"]
    assert f"[p.9]\n## {title}" in out and _strip(out) == clean


def test_repeated_guide_line_does_not_decide_the_page():
    """쪽마다 되풀이되는 안내문은 처음 나온 곳에 맞는다 — 그 쪽에만 있는 글로 자리를 정한다(영어 교재 322쪽)."""
    guide = "실제 상황에서 대화가 가능하도록 패턴식으로 기본 문장을 되풀이하여 훈련합니다."
    clean = f"{_P1}\n\n{guide}\n\n{_P2}\n\n{guide}\n\n{_P3}"
    out, _ = page_marks.mark_pages(clean, [(1, _P1 + "\n" + guide + "\n" + _P2), (2, guide + "\n" + _P3)])
    assert out.endswith(f"{_P2}\n\n[p.2]\n{guide}\n\n{_P3}")


def test_removed_page_head_does_not_pull_mark_into_previous_page():
    """쪽 첫 줄(머리글)이 정제에서 지워졌으면 그만큼 앞 쪽 끝으로 끌려가지 않는다."""
    clean = f"{_P1}\n\n{_P2}"
    out, _ = page_marks.mark_pages(clean, [(1, _P1), (2, "제삼부 경영의 새로운 바탕과 질서 이야기\n" + _P2)])
    assert out == f"[p.1]\n{_P1}\n\n[p.2]\n{_P2}"


def test_mark_stays_out_of_the_place_kept_for_a_figure():
    """표·도식을 채울 자리 안에 쪽 표지가 들어가면 채울 때 함께 지워진다. 그 쪽의 표면 표지 뒤에 온다."""
    spot = "<!-- 도식 p2-1 -->\n<!-- /도식 p2-1 -->"
    out, _ = page_marks.mark_pages(f"{_P1}\n\n{spot}\n\n{_P2}", [(1, _P1), (2, "⟨TABLE:2-1⟩\n" + _P2)])
    assert f"[p.2]\n{spot}\n\n{_P2}" in out
    full = spot.replace("\n", "\n| 가 | 나 |\n| --- | --- |\n")
    out, _ = page_marks.mark_pages(f"{_P1}\n\n{full}\n\n{_P2}", [(1, _P1), (2, "⟨TABLE:2-1⟩\n" + _P2)])
    assert f"[p.2]\n{full}\n\n{_P2}" in out

def test_page_turning_inside_heading_keeps_heading_whole():
    """쪽이 제목 줄 중간에서 바뀌어도 제목을 끊지 않는다 — 제목 속 '?' 는 문장 끝이 아니다
    (StrategicalThinking '[도구 4] … 시장 접근율인가? 승률인가?' 가 [p.344] 로 두 줄이 됨, 2026-11-08)."""
    head = "### 승패 분석 : 시장 접근율인가? 승률인가?"
    clean = f"{_P1}\n\n{head}\n\n{_P3}"
    out, _ = page_marks.mark_pages(clean, [(1, _P1 + " 승패 분석"), (2, "시장 접근율인가? 승률인가?\n" + _P3)])
    assert head + "\n" in out and "[p.2]\n" + _P3 in out


def test_mark_not_inside_markdown_table():
    """쪽 시작이 표 안이면 표가 끝난 뒤에 — 표를 깨지 않는다."""
    table = "| 구분 | 낮음 | 높음 |\n| --- | --- | --- |\n| 가치 | 시장점유율이 낮은 사업부 | 성장률이 높은 사업부 |"
    clean = f"{_P1}\n\n{table}\n\n{_P3}"
    out, _ = page_marks.mark_pages(clean, [(1, _P1), (2, "시장점유율이 낮은 사업부 성장률이 높은 사업부\n" + _P3)])
    assert table in out and "\n[p.2]\n" in out.split(table)[1]


def test_structured_texts_adds_marks_to_md_and_txt():
    """txt+md 짝 — 두 파일 모두 같은 쪽 표지(사용자 결정 2026-10-24)."""
    import ocr_gradio
    clean = f"{_P1}\n\n{_P2}\n"
    pages = [(3, _P1), (4, _P2)]
    txt, md = ocr_gradio._structured_texts(clean, {"toc_entries": []}, OutputFormat.TXT, [], pages)
    assert "[p.3]" in txt and "[p.4]" in txt and txt == md
    # 쪽 정보가 없으면(txt 입력) 지금처럼 그대로
    assert ocr_gradio._structured_texts(clean, {"toc_entries": []}, OutputFormat.TXT, []) == (clean, clean)


# ── 문서 정보 머리말(intent 작업 4) ──────────────────────────────────────────────
def test_book_name_from_filename():
    """파일명 '책제목_저자' — 끝의 날짜·상태 표시는 뗀다. 칸이 하나면 저자 없음."""
    import ocr_gradio
    assert ocr_gradio._book_name("20261024_062842_NextSociety_피터드러커.pdf") == ("NextSociety", "피터드러커")
    assert ocr_gradio._book_name("1001가지기독교명언_론로즈_20240302.pdf") == ("1001가지기독교명언", "론로즈")
    assert ocr_gradio._book_name("1Q84_MurakamiHaruki_기울기 보정.pdf") == ("1Q84", "MurakamiHaruki")
    assert ocr_gradio._book_name("2천년의강의_사마천의생각경영법_김원중.pdf") == ("2천년의강의 사마천의생각경영법", "김원중")
    assert ocr_gradio._book_name("BCG의6가지성공전략_원문.pdf") == ("BCG의6가지성공전략", "")
    assert ocr_gradio._book_name("GameTheory.pdf") == ("GameTheory", "")
    # 동영상을PDF로 가 만드는 이름 — 앞 날짜·뒤 판 번호는 제목·저자가 아니다(2026-12-26)
    assert ocr_gradio._book_name("20261225_내인생의책_공병호_v01.pdf") == ("내인생의책", "공병호")
    assert ocr_gradio._book_name("20261226_내삶을빛내는행복잠언3000_2_v01.pdf") == ("내삶을빛내는행복잠언3000 2", "")


def test_book_name_author_first_when_front_text_says_so():
    """'저자_책제목' 파일명 — 앞쪽 글에 '마이클 포터 지음' 이 있으면 순서를 바꾼다(마이클포터_경쟁전략 실측)."""
    import ocr_gradio
    front = "경쟁전략\nCOMPETITIVE STRATEGY 마이클 포터 지음 조동성 옮김"
    assert ocr_gradio._book_name("20261106_044132_마이클포터_경쟁전략.pdf", front) == ("경쟁전략", "마이클포터")
    # 앞쪽 글이 파일명 순서와 맞으면 그대로
    assert ocr_gradio._book_name("NextSociety_피터드러커.pdf", "피터 드러커 지음") == ("NextSociety", "피터드러커")


def test_structured_texts_doc_header_md_and_txt():
    """맨 앞 문서 정보 — 책·저자(파일명 기준 추정)·원본 파일·쪽 수·처리일·장절 결과·쪽 표지 뜻. MD 는 인용 블록,
    TXT 는 같은 줄에서 기호만 뺀다. 본문(차례·쪽 표지)은 그 뒤에 그대로."""
    import ocr_gradio
    clean = f"{_P1}\n\n{_P2}\n"
    rep = {"toc_entries": [], "toc_note": "차례를 찾지 못해 장·절 정비 없이 정제"}
    info = {"name": "NextSociety_피터드러커.pdf", "pages": 374}
    txt, md = ocr_gradio._structured_texts(clean, rep, OutputFormat.TXT, [], [(3, _P1), (4, _P2)], info)
    head, body = md.split("\n\n", 1)
    assert head.startswith("> **문서 정보**") and all(l.startswith(">") for l in head.split("\n"))
    for s in ("NextSociety", "피터드러커", "파일명 기준", "NextSociety_피터드러커.pdf", "PDF 374쪽", "처리일",
              "차례를 찾지 못해", "[p.N]"):
        assert s in head
    assert body.startswith("[p.3]\n" + _P1)
    t_head, t_body = txt.split("\n\n", 1)
    assert ">" not in t_head and "**" not in t_head and "NextSociety_피터드러커.pdf" in t_head
    assert t_body == body
