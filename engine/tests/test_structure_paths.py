"""뼈대(R-25)·따로 놓인 글(R-24)이 모든 처리 경로에서 최종 문서까지 이어지는지 — 2026-12-27.

쪽 모양은 판독 때만 잴 수 있어, 쪽 결과를 만들거나 저장·복구하는 곳 하나만 놓쳐도 조용히 평문으로 돌아간다."""
from types import SimpleNamespace

import ocr_gradio
from core import page_store
from core.types import OCREngine, OCRResult
from tools import reprocess_book
from tests.test_page_heads import NAMES, _book

NL = chr(10)
BODY = "본문 글이 여기에서 시작하여 한 문단을 이룬다."
TEXTS = ["아침마다 강가를 걷던 노인은 물소리를 들으며 지난날을 떠올렸다.", "시장에는 갓 구운 빵 냄새가 퍼지고 사람들이 줄을 섰다.",
         "학자들은 오래된 문서를 펼쳐 놓고 밤새 토론을 벌였다.", "겨울이 지나자 들판에는 푸른 싹이 돋아나기 시작했다.",
         "아이들은 운동장에 모여 연을 날리며 크게 웃었다."]      # 쪽마다 달라야 머리글로 지워지지 않는다


def _pages(correct):
    out = []
    for i, (t, h) in enumerate(zip(NAMES, _book(NAMES))):
        res = OCRResult(text=NL.join([t, TEXTS[i], "⟨TABLE:0-201⟩"]), confidence=95, engine=OCREngine.RAPIDOCR, heads=h,
                        side_blocks=[("주", [f"낱말 풀이 {'가나다라마'[i]} 항목의 설명"])])
        out.append(ocr_gradio._finalize(res, i + 1, [], False, 0, correct=correct))
    return out


def _check(md):
    lines = md.split(NL)
    assert [l for l in lines if l.startswith("# ")] == ["# 차례"] + ["# " + t for t in NAMES]
    assert sum(l.startswith("> [주] 낱말 풀이") for l in lines) == len(NAMES)
    assert all("- " + t in lines for t in NAMES)          # 맨 앞 차례 목록


def test_saved_pages_and_reprocess(tmp_path):
    f = page_store.save(tmp_path / "책_쪽원문.json", _pages(False), {"source": "책.pdf", "options": {}})
    _check(reprocess_book.refine_from_pages(f)[0])


def test_resumed_pages_keep_structure(tmp_path, monkeypatch):
    pages = _pages(False)
    body = (NL * 2).join(ocr_gradio._ckpt_chunk(p) for p in pages + pages[-1:])
    monkeypatch.setattr(ocr_gradio, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(ocr_gradio.remake_md, "read_raw_pages",
                        lambda f: ([(i + 1, c.split(NL, 1)[1]) for i, c in enumerate(body.split(NL * 2))], None))
    (tmp_path / "책_OCR중.txt").write_text("", encoding="utf-8")
    restored, _ = ocr_gradio._resume_pages("책")
    assert [p.heads for p in restored] == [p.heads for p in pages]
    assert [p.figures for p in restored] == [p.figures for p in pages]


def test_read_page_passes_structure(monkeypatch):
    """한 권 처리·이어하기·일괄 처리가 함께 쓰는 _process_page 가 판독 결과의 뼈대를 그대로 넘긴다."""
    from PIL import Image
    seen = {}
    head = _book(NAMES[:1])[0]

    def fake(img, **kw):
        seen.update(kw)
        return OCRResult(text=NAMES[0] + NL + BODY, confidence=95, engine=OCREngine.RAPIDOCR, heads=head)
    monkeypatch.setattr(ocr_gradio.rapidocr_engine, "smart_run", fake)
    monkeypatch.setattr(ocr_gradio.blank_detector, "check", lambda *a, **k: SimpleNamespace(is_blank=False))
    page, _ = ocr_gradio._process_page(Image.new("RGB", (400, 600), "white"), 1, "kor+eng", True, True, True, False, 0,
                                       correct=False)
    assert seen["lift_blocks"] is True and page.heads == head
