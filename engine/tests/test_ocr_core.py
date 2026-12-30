"""공용 RapidOCR 코어(ocr_core.py) 단위 테스트 및 3개 프로그램 동기화 강제 검사."""
from __future__ import annotations

import hashlib
import io
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pymupdf
from PIL import Image

from core import ocr_core


def test_build_rapidocr_params_tuned_and_langs(monkeypatch):
    monkeypatch.delenv("OCR_INTRA_THREADS", raising=False)
    monkeypatch.delenv("OCR_MAX_SIDE_LEN", raising=False)
    monkeypatch.delenv("OCR_DET_LIMIT_SIDE", raising=False)
    ko = ocr_core.build_rapidocr_params("kor+eng", workers=1)
    assert ko["Global.use_cls"] is False
    assert ko["Global.max_side_len"] == 4000
    assert ko["Det.limit_type"] == "max"
    assert ko["Det.limit_side_len"] == 1600
    assert ko["EngineConfig.onnxruntime.enable_cpu_mem_arena"] is True
    assert ko["EngineConfig.onnxruntime.inter_op_num_threads"] == 1
    assert ko["Rec.lang_type"].name == "KOREAN"
    assert ko["Rec.ocr_version"].name == "PPOCRV5"

    en = ocr_core.build_rapidocr_params("en", workers=4)
    assert en["Rec.lang_type"].name == "EN"
    assert en["Rec.rec_batch_num"] == 16

    ch = ocr_core.build_rapidocr_params("ch", workers=1)
    assert "Rec.lang_type" not in ch

    monkeypatch.setenv("OCR_INTRA_THREADS", "3")
    assert ocr_core.build_rapidocr_params("kor", workers=1)["EngineConfig.onnxruntime.intra_op_num_threads"] == 3


def test_get_thread_engine_isolates_threads_and_invalidates_on_monkeypatch(monkeypatch):
    import rapidocr

    ocr_core.clear_thread_cache()
    created = []

    class FakeA:
        def __init__(self, params=None):
            created.append(("A", threading.get_ident(), params))

    monkeypatch.setattr(rapidocr, "RapidOCR", FakeA)
    e1 = ocr_core.get_thread_engine("korean")
    e2 = ocr_core.get_thread_engine("korean")
    assert e1 is e2

    other = {}

    def worker():
        other["eng"] = ocr_core.get_thread_engine("korean")

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert other["eng"] is not e1

    class FakeB:
        def __init__(self, params=None):
            created.append(("B", threading.get_ident(), params))

    monkeypatch.setattr(rapidocr, "RapidOCR", FakeB)
    e3 = ocr_core.get_thread_engine("korean")
    assert isinstance(e3, FakeB)


def test_prepare_ocr_rgb_upscales_only_small_images():
    big = np.full((2400, 1600, 3), 255, dtype=np.uint8)
    out_big, s_big = ocr_core.prepare_ocr_rgb(big)
    assert out_big is big and s_big == 1.0

    small = np.full((800, 600, 3), 255, dtype=np.uint8)
    out_sm, s_sm = ocr_core.prepare_ocr_rgb(small)
    assert s_sm > 1.2 and out_sm.shape[1] >= 900


def test_rescue_low_conf_lines_adopts_only_genuine_gains():
    rgb = np.full((200, 600, 3), 245, dtype=np.uint8)
    rgb[40:80, 30:550] = 30
    rgb[110:150, 30:550] = 30
    txts = ["오류문장", "좋은문장", "짧음"]
    scores = [0.70, 0.96, 0.72]
    boxes = [
        [[20, 35], [560, 35], [560, 85], [20, 85]],
        [[20, 105], [560, 105], [560, 155], [20, 155]],
        [[20, 110], [560, 110], [560, 160], [20, 160]],
    ]

    class FakeEngine:
        def __init__(self):
            self.use_det = True

        def text_rec(self, rec_input):
            assert len(rec_input.img) == 2
            return SimpleNamespace(txts=["정상문장", "가" * 20], scores=[0.93, 0.95])

    eng = FakeEngine()
    out_t, out_s, rescued = ocr_core.rescue_low_conf_lines(eng, rgb, txts, scores, boxes)
    assert rescued == 1
    assert out_t == ["정상문장", "좋은문장", "짧음"]
    assert out_s[0] == 0.93 and out_s[1] == 0.96 and out_s[2] == 0.72
    assert eng.use_det is True


def test_extract_pdf_page_rgb_direct_and_text_fallback():
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), (240, 235, 225)).save(buf, format="PNG")
    doc = pymupdf.open()
    try:
        # 1쪽: 전면 단일 이미지 → 무재샘플 직접 추출
        p0 = doc.new_page(width=200, height=300)
        p0.insert_image(p0.rect, stream=buf.getvalue())
        arr0 = ocr_core.extract_pdf_page_rgb(doc, 0, dpi=72)
        assert arr0.shape == (600, 400, 3)

        # 2쪽: 텍스트 오버레이 포함 → pixmap 폴백
        p1 = doc.new_page(width=200, height=300)
        p1.insert_image(p1.rect, stream=buf.getvalue())
        p1.insert_text((20, 40), "overlay text")
        arr1 = ocr_core.extract_pdf_page_rgb(doc, 1, dpi=72)
        assert arr1.shape == (300, 200, 3)
    finally:
        doc.close()


def test_ocr_core_identical_across_all_three_programs():
    """01_OCR · 02_MyOCR · 03_파일형식변환기_MD 의 ocr_core.py 가 바이트 동일(CRLF 무시)해야 한다."""
    mine = Path(ocr_core.__file__)
    ws = mine.resolve().parents[3]
    peers = [
        ws / "02_MyOCR" / "engine" / "ocr_core.py",
        ws / "03_파일형식변환기_MD" / "engine" / "core" / "ocr_core.py",
    ]
    base_md5 = hashlib.md5(mine.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    for peer in peers:
        assert peer.is_file(), f"공용 모듈 누락: {peer}"
        peer_md5 = hashlib.md5(peer.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert peer_md5 == base_md5, f"ocr_core.py 불일치: {peer}"
