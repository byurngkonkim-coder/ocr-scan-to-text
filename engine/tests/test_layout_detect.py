"""배치 감지와 빈 식별자(core/layout_detect.py, 2026-12-20) — OCR 때 자리를 남기고 보강이 그 자리만 채운다.
지켜야 할 것: 표·도식 없는 쪽은 보내지 않는다, 식별자는 정제를 지나도 남는다, 채우지 않은 식별자는 TXT 에 없다."""
import pytest
from PIL import Image

import ocr_gradio
import test_figure_enrich as T
from core import figure_enrich as fe, layout_detect, object_place, rapidocr_engine, writer
from core.types import OCREngine, OCRResult, OutputFormat, PageResult
from tools import agy_enrich

_BOX = [.1, .4, .9, .6]


def test_overlapping_boxes_become_one_object():
    got = layout_detect.merge([("table", [.1, .5, .9, .8]), ("image", [.1, .1, .5, .3]), ("table", [.1, .55, .9, .85])])
    assert got == [("image", [.1, .1, .5, .3]), ("table", [.1, .5, .9, .85])]
    assert layout_detect.merge([("table", [.2, .2, .4, .4]), ("image", [.1, .1, .9, .9])])[0][0] == "mixed"


def test_photo_without_text_is_not_an_object(monkeypatch):
    monkeypatch.setattr(layout_detect, "boxes", lambda im: [("image", [0, 0, 1, .3]), ("chart", [0, .4, 1, .6]), ("table", [0, .7, 1, 1])])
    monkeypatch.setattr(layout_detect, "_text_lines", lambda im, box: 0 if box[1] == 0 else 6)
    assert [o["kind"] for o in layout_detect.objects(Image.new("RGB", (10, 10)))] == ["도식", "표"]


def _process(monkeypatch, objects):
    monkeypatch.setattr(layout_detect, "available", lambda: True)
    monkeypatch.setattr(layout_detect, "objects", objects)
    monkeypatch.setattr(ocr_gradio.blank_detector, "check", lambda im, fast=False: type("B", (), {"is_blank": False, "reason": ""}))
    monkeypatch.setattr(ocr_gradio.figure_detector, "detect", lambda im, lang="": type("D", (), {"regions": [], "masked_image": None}))
    lines = ["표 위에 있는 본문 문장이다.", "깨진 판독", "표 아래에 있는 본문 문장이다."]
    boxes = [[[0, y], [90, y], [90, y + 5], [0, y + 5]] for y in (10, 45, 80)]

    def run(im, anchors=None, **kw):
        return OCRResult(text="\n".join(rapidocr_engine._insert_anchors(lines, boxes, 100, anchors)), confidence=95.0,
                         engine=OCREngine.RAPIDOCR, has_jamo_split=False)
    monkeypatch.setattr(ocr_gradio.rapidocr_engine, "smart_run", run)
    return ocr_gradio._process_page(Image.new("RGB", (100, 100), "white"), 6, "kor+eng", True, True, False,
                                    False, 0, False)


def test_ocr_leaves_an_empty_identifier_at_the_object(monkeypatch):
    page, _ = _process(monkeypatch, lambda im: [{"kind": "표", "box": _BOX}])
    md = writer.place_tables(page.corrected_text, [page])
    assert md.index("표 위에") < md.index("<!-- 표 p6-1 -->") < md.index("<!-- /표 p6-1 -->") < md.index("표 아래에")
    assert "p6-1" not in fe.hints_of(page)                     # 보낼 '읽은 글자' 에 섞이지 않는다
    txt, md2 = ocr_gradio._structured_texts(md, None, OutputFormat.TXT, [], [(6, page.raw_text)], {"name": "시험", "pages": 9})
    assert "<!--" not in txt and "<!-- 표 p6-1 -->" in md2


def test_detection_failure_keeps_the_text(monkeypatch):
    def boom(im):
        raise RuntimeError("모델 오류")
    page, logs = _process(monkeypatch, boom)
    assert "표 아래에" in page.corrected_text and any("감지 실패" in l for l in logs)


def test_lost_empty_identifier_is_not_appended():
    page = PageResult(page_num=6, raw_text="", corrected_text="본문", engine=OCREngine.RAPIDOCR, confidence=1.0,
                      figures=["[표 101]\n" + object_place.empty("표 p6-1")])
    assert writer.place_tables("본문", [page]) == "본문"


def test_empty_identifier_is_filled_and_broken_lines_are_cleared():
    table = "| 구분 | 수출 |\n| --- | --- |\n| 건수 | 10 |"
    md = f"위 본문 문장이 여기 있다.\n\n{object_place.empty('표 p6-1')}\n\n구분 수출\n건수 10\n\n아래 본문 문장이 여기 있다.\n"
    out, rep = object_place.put(md, {6: f"글자가 달라 자리를 못 찾는 줄\n\n{table}\n\n여기도 못 찾는 줄이다"})
    assert rep == {"done": ["표 p6-1"], "held": {}}
    assert out == f"위 본문 문장이 여기 있다.\n\n{object_place.mark('표 p6-1', table)}\n\n아래 본문 문장이 여기 있다.\n"


@pytest.mark.parametrize("found, asked_pages", [({6: [1]}, 1), ({5: [1], 6: [], 7: [1]}, 0)])
def test_only_detected_pages_are_sent(tmp_path, monkeypatch, found, asked_pages):
    """글로 짐작한 대상(6쪽)이라도 감지에 표·도식이 없으면 보내지 않는다. 첫 쪽·끝 쪽은 표지로 보아 뺀다."""
    md, _ = T._env(tmp_path, monkeypatch, [])
    monkeypatch.setattr(agy_enrich, "_save_images", lambda src, nos, work, name, at: {n: work / f"{n}.png" for n in nos})
    monkeypatch.setattr(agy_enrich, "page_map", lambda src, total: {n: n for n in (5, 6, 7)})
    monkeypatch.setattr(layout_detect, "available", lambda: True)
    monkeypatch.setattr(fe, "_render", lambda pdf, n: n)
    monkeypatch.setattr("core.pdf_splitter.iter_pdf_pages", lambda pdf, dpi, first_page, last_page: iter([first_page]))
    looked, asked = [], []
    monkeypatch.setattr(layout_detect, "objects", lambda im, full=None: looked.append(im) or found.get(im, []))

    def ask(q, model):
        asked.append(q)
        return f"=== p6 ===\n{T._G6}\n"
    for _ in range(2):
        agy_enrich.run_book(md, ask=ask, work_root=tmp_path / "작업", backup_dir=tmp_path / "백업")
    assert len(asked) == asked_pages and looked == [5, 6, 7]     # 두 번째는 다시 보지도 보내지도 않는다


def test_chapter_cover_is_not_an_object(monkeypatch):
    """쪽을 거의 덮는 그림은 장 표지다 — 보낸 78쪽 중 3쪽이 이 낭비였다. 쪽을 덮는 표는 남긴다."""
    monkeypatch.setattr(layout_detect, "_text_lines", lambda im, box: 9)
    for kind, want in (("image", 0), ("table", 1)):
        monkeypatch.setattr(layout_detect, "boxes", lambda im: [(kind, [.01, 0, 1, .98])])
        assert len(layout_detect.objects(Image.new("RGB", (10, 10)))) == want
