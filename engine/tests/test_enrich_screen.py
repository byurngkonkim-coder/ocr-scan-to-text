"""② 일괄 처리 화면 ④ 표·도식 보강 칸 — 고르면 바로 쪽을 세고, 모두 선택 버튼, 파일별 진행 표(2026-12-13 사용자 요청)."""
import pytest

ocr_gradio = pytest.importorskip("ocr_gradio")
figure_enrich = ocr_gradio.figure_enrich

_ROW = {"targets": 3, "sent": 2, "done": [5, 6], "failed": {7: "분량"}, "skipped": {}, "status": "완료",
        "backup": None}


@pytest.fixture
def results(monkeypatch, tmp_path):
    for n in ("가.md", "나.md", "다.md"):
        (tmp_path / n).write_text("[p.1]\n본문\n", encoding="utf-8")
    monkeypatch.setattr(ocr_gradio, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(ocr_gradio, "_enrich_choices", lambda: ["가.md", "나.md", "다.md"])
    monkeypatch.setattr(figure_enrich.gemini_vision, "is_available", lambda: True)
    monkeypatch.setattr(figure_enrich, "plan", lambda p: {"targets": 4, "to_send": 2, "pdf": True, "skip": ""})
    return tmp_path


def test_unenriched_pick_skips_books_with_saved_enrichment(results, monkeypatch):
    """'보강 안 한 것 모두 선택' — 받아 둔 보관분(_재처리/_표도식/이름.json)이 있고 보낼 쪽도 없는 책은 뺀다."""
    monkeypatch.setattr(figure_enrich, "plan", lambda p: {"targets": 4, "to_send": 0, "pdf": True, "skip": ""})
    keep = figure_enrich.cache_path(results / "나.md")
    keep.parent.mkdir(parents=True)
    keep.write_text("{}", encoding="utf-8")
    assert ocr_gradio._enrich_unenriched() == ["가.md", "다.md"]


def test_selecting_counts_pages_without_pressing_a_button(results):
    """고른 목록이 바뀌면 그 자리에서 센다 — 세어 본 목록 그대로일 때만 실행 버튼이 켜진다(구글 전송 확인)."""
    note, counted, btn = ocr_gradio._enrich_count(["가.md", "나.md"])
    assert counted == ["가.md", "나.md"] and "4쪽" in btn["value"] and btn["interactive"] is True
    assert "책 2권 · 4쪽" in note


def test_run_shows_progress_per_file(results, monkeypatch):
    """실행 중 표 — 끝난 책은 결과, 지금 책은 'n/m쪽', 남은 책은 '대기'."""
    seen = []

    def fake_enrich(md_path, backup_dir=None, progress=None, **kw):
        progress(1, 2)
        seen.append(md_path.name)
        return {"name": md_path.name, **_ROW}

    monkeypatch.setattr(figure_enrich, "enrich", fake_enrich)
    outs = [o[0] for o in ocr_gradio._enrich_run(["가.md", "나.md"], ["가.md", "나.md"])]
    assert seen == ["가.md", "나.md"]
    first = outs[0]
    assert "가.md" in first and "나.md" in first and "대기" in first
    final = outs[-1]
    assert final.count("보강 2쪽") == 2 and "불합격 1쪽" in final and "대기" not in final


def test_unenriched_pick_keeps_partly_enriched_books(results, monkeypatch):
    """중간에 멈춰 보관분이 있어도 보낼 쪽이 남았으면 고른다(Gemini 검토 2026-12-13)."""
    for n in ("가.md", "나.md"):
        c = figure_enrich.cache_path(results / n)
        c.parent.mkdir(parents=True, exist_ok=True)
        c.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(figure_enrich, "plan", lambda p: {"targets": 4, "to_send": 2 if p.name == "가.md" else 0,
                                                          "pdf": True, "skip": ""})
    assert ocr_gradio._enrich_unenriched() == ["가.md", "다.md"]


def test_run_refuses_when_a_book_was_added_after_counting(results, monkeypatch):
    """센 뒤에 책을 더 고르면 그 책이 말없이 빠지지 않게 — 다시 세라고 한다."""
    monkeypatch.setattr(figure_enrich, "enrich", lambda *a, **k: pytest.fail("보내면 안 된다"))
    out = list(ocr_gradio._enrich_run(["가.md", "나.md"], ["가.md"]))
    assert "다시 센" in out[-1][0]


def test_closing_the_run_stops_sending(results, monkeypatch):
    """화면을 닫거나 실행을 취소하면(제너레이터 종료) 보내던 쪽까지만 받고 멈춘다."""
    import threading
    go = threading.Event()

    def slow(md_path, backup_dir=None, progress=None, **kw):
        go.wait(5)
        return {"name": md_path.name, **_ROW}

    monkeypatch.setattr(figure_enrich, "enrich", slow)
    g = ocr_gradio._enrich_run(["가.md"], ["가.md"])
    next(g)
    g.close()
    assert figure_enrich.stop.is_set()
    go.set()
    for t in threading.enumerate():
        if t.name == "figure-enrich":
            t.join(5)
    figure_enrich.stop.clear()


def test_run_marks_a_failed_book_and_goes_on(results, monkeypatch):
    def fake_enrich(md_path, backup_dir=None, progress=None, **kw):
        if md_path.name == "가.md":
            raise RuntimeError("끊김")
        return {"name": md_path.name, **_ROW}

    monkeypatch.setattr(figure_enrich, "enrich", fake_enrich)
    final = list(ocr_gradio._enrich_run(["가.md", "나.md"], ["가.md", "나.md"]))[-1][0]
    assert "실패 — RuntimeError: 끊김" in final and "보강 2쪽" in final
