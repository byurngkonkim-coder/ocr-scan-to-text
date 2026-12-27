"""tools/reread_pdf — 멈추면 저장하고, 이어서 읽고, 한 쪽 오류로 책을 버리지 않고, 글자 있는 PDF 는 판독하지 않는다."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import reread_pdf as rp  # noqa: E402
import ocr_gradio as og  # noqa: E402
from core import page_store, pdf_text_layer  # noqa: E402
from core.types import OCREngine, PageResult  # noqa: E402


@pytest.fixture
def fake(monkeypatch):
    read = []
    monkeypatch.setattr(pdf_text_layer, "is_available", lambda: False)
    monkeypatch.setattr(og, "_page_plan", lambda f, start_page=1, notes=None: (5, ((n, n) for n in range(start_page, 6))))

    def page(img, n, *a, **k):
        read.append(n)
        if n == 4:
            raise RuntimeError("깨진 쪽")
        return PageResult(page_num=n, raw_text=f"{n}쪽 글", corrected_text="", engine=OCREngine.RAPIDOCR, confidence=90.0), []
    monkeypatch.setattr(og, "_process_page", page)
    return read


def test_stop_saves_and_next_run_continues(tmp_path, fake):
    saved, stop = tmp_path / "책.json", tmp_path / "_멈춤"
    stop.touch()
    assert rp.read_pages(tmp_path / "책.pdf", saved, stop) is None
    assert fake == [1] and len(page_store.load(saved)[0]) == 1
    stop.unlink()
    pages, meta = rp.read_pages(tmp_path / "책.pdf", saved, stop)
    assert fake == [1, 2, 3, 4, 5]                      # 읽은 쪽은 다시 읽지 않는다
    assert [p.page_num for p in pages] == [1, 2, 3, 4, 5] and meta["total_pages"] == 5
    assert "처리 오류" in pages[3].review_reason and pages[4].raw_text == "5쪽 글"
    assert len(page_store.load(saved)[0]) == 5


def test_text_layer_pdf_is_not_ocred(tmp_path, fake, monkeypatch):
    monkeypatch.setattr(pdf_text_layer, "is_available", lambda: True)
    monkeypatch.setattr(pdf_text_layer, "analyze", lambda *a, **k: type("I", (), {"is_digital": True})())
    with pytest.raises(ValueError, match="글자가 들어 있는"):
        rp.read_pages(tmp_path / "책.pdf", tmp_path / "책.json", tmp_path / "_멈춤")
    assert not fake


def test_refuses_to_write_over_old_folder(tmp_path):
    with pytest.raises(SystemExit):
        rp.main(tmp_path / "목록.tsv", tmp_path, tmp_path, tmp_path)


def test_book_is_made_from_new_reading_not_from_old_store(tmp_path, fake, monkeypatch):
    from core import storage_manager
    old_store = tmp_path / "보관소.json"
    old_store.write_text("옛 판독", encoding="utf-8")
    monkeypatch.setattr(storage_manager, "page_file_path", lambda *_: old_store)
    used = []
    monkeypatch.setattr(rp.im, "one", lambda s, o, n: used.append(storage_manager.page_file_path(s)) or [s, "합격", "", 0])
    row = rp.one("책", tmp_path / "책.pdf", tmp_path / "옛", tmp_path)
    assert used == [tmp_path / "_판독중" / "책.json"] and old_store.read_text(encoding="utf-8") == "옛 판독"
    assert row[1] == "확인 필요" and "읽지 못한 쪽 1" in row[2]
