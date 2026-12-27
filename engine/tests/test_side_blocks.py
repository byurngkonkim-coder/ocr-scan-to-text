"""따로 놓인 글 R-24 — 주석·인용·상자는 떼고, 제목·목록·본문은 그대로(2026-12-26 실측 좌표 축약)."""
import numpy as np

import ocr_gradio
from core import figure_enrich, side_blocks as sb, writer
from core.types import OCREngine, OCRResult, PageResult

NL = chr(10)


def _page(rows, h=24):
    """rows: (글, 글자 폭, 왼쪽, 앞 간격) → 줄, 상자."""
    y, lines, boxes = 100, [], []
    for t, w, x, gap in rows:
        y += gap
        x1 = x + w * sb._units(t)
        lines.append(t); boxes.append([[x, y], [x1, y], [x1, y + h], [x, y + h]])
        y += h
    return lines, boxes


BODY = "가나다라마바사아자차카타파하가나다라마바사아자차카타파하가나다라마바사아자차카타파하"
B = [(BODY, 16, 100, 4)] * 8


def test_small_note_is_lifted():
    lines, boxes = _page(B + [("방사 신선의 술법을 닦는 사람", 12.6, 98, 36), ("하 요순시대 이후 있었다고 전해지는 왕조", 12.6, 98, 14)]
                         + [(BODY, 16, 100, 60)] * 3)
    out, _, blocks = sb.lift(lines, boxes)
    assert blocks == [("주", ["방사 신선의 술법을 닦는 사람", "하 요순시대 이후 있었다고 전해지는 왕조"])]
    assert out[8] == "⟨TABLE:0-201⟩" and len(out) == 12


def test_inset_quote_is_lifted():
    q = BODY + "가나다"
    lines, boxes = _page(B + [(q, 14.3, 130, 64), (q, 14.3, 130, 3), (q[:20], 14.3, 130, 3)] + [(BODY, 16, 100, 64)] * 3)
    (kind, paras), = sb.lift(lines, boxes)[2]
    assert kind == "글" and len(paras) == 1


def test_numbered_note_needs_its_mark_in_body():
    note = ("15)국제노동기구는 노동 문제를 다루는 국제연합의 전문기구이다", 15.6, 100, 100)
    cited = [(BODY[:20] + "ILO15)같은 " + BODY[:14], 16, 100, 4)]
    tail = [(BODY, 16, 100, 100)] * 2
    assert sb.lift(*_page(B + cited + [note] + tail))[2][0][0] == "주"
    assert sb.lift(*_page(B + [note] + tail))[2] == []


def test_body_titles_and_lists_are_kept():
    keep = [("전략을 위한 프레임워크", 19.4, 100, 120), ("*전략이 성공적일 경우 그에 수반될 책임을 감당하기가 망설여진다", 16.8, 116, 70),
            ("*지시를 따르고 전술을 수행하는 것에 익숙해져 있다", 16.5, 116, 24), ("1.주관적 안녕감", 14.8, 118, 60)]
    lines, boxes = _page(B + keep + B)
    assert sb.lift(lines, boxes) == (lines, boxes, [])


def test_shaded_and_framed_box():
    lines, boxes = _page(B + [(BODY, 16, 100, 40)] * 1 + [(BODY, 16, 100, 4)] + [(BODY, 16, 100, 40)] * 1 + B)
    img = np.full((1400, 900, 3), 255, np.uint8)
    y0, y1 = int(boxes[8][0][1]) - 10, int(boxes[9][2][1]) + 10
    shaded = img.copy(); shaded[y0:y1] = 225
    framed = img.copy(); framed[y0:y0 + 2] = 0; framed[y1:y1 + 2] = 0
    assert sb.lift(lines, boxes, img)[2] == []
    assert [k for k, _ in sb.lift(lines, boxes, shaded)[2]] == ["글"]
    assert [k for k, _ in sb.lift(lines, boxes, framed)[2]] == ["글"]


def test_page_result_places_block_and_is_not_a_figure():
    text = NL.join(["첫 문단은 여기에서 끝난다.", "⟨TABLE:0-201⟩", "다음 문단은 여기에서 시작한다."])
    res = OCRResult(text=text, confidence=95, engine=OCREngine.RAPIDOCR, side_blocks=[("주", ["방사 신선의 술법을 닦는 사람"])])
    page = ocr_gradio._finalize(res, 7, [], False, 0)
    out = writer.place_tables(page.corrected_text, [page])
    assert "⟨TABLE:7-201⟩" in page.raw_text
    assert out.split(NL * 2) == ["첫 문단은 여기에서 끝난다.", "> [주] 방사 신선의 술법을 닦는 사람", "다음 문단은 여기에서 시작한다."]
    assert figure_enrich.targets([page]) == []


def test_note_inside_sentence_moves_after_it():
    a, b = "이 책은 오래전부터 여러 사람이 함께 읽으며 다듬어 온 그런", "책이라고 말할 수 있다."
    text = NL.join([a, "", "> [주] 방사 신선의 술법을 닦는 사람", "", b])
    assert sb.heal(text) == a + " " + b + NL * 2 + "> [주] 방사 신선의 술법을 닦는 사람"
    done = text.replace("그런", "그렇다.")
    assert sb.heal(done) == done


def test_classical_verse_and_inline_latin_are_body():
    verse = ("子張이 問善人之道한대 子曰, 不踐迹이나", 12, 100, 40)
    latin = ("가트너Gartner의 연구원이던 재키 펜Jackie Fenn이 만들었다", 12, 100, 40)
    lines, boxes = _page(B + [verse, latin] + [(BODY, 16, 100, 40)])
    assert sb.lift(lines, boxes)[2] == []
