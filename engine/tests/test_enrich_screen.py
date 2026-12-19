"""② 일괄 처리 화면 ④ 표·도식 보강 칸 — 폴더·저장 폴더·모델을 고르고, 실행·일시 멈춤·이어서·중지(2026-12-19 일원화)."""
import pytest

ocr_gradio = pytest.importorskip("ocr_gradio")
figure_enrich, agy_enrich = ocr_gradio.figure_enrich, ocr_gradio.agy_enrich


@pytest.fixture
def results(monkeypatch, tmp_path):
    for n in ("가.md", "나.md", "다.md"):
        (tmp_path / n).write_text("[p.1]\n본문\n", encoding="utf-8")
    (tmp_path / "쪽원문없음.md").write_text("본문", encoding="utf-8")
    monkeypatch.setattr(ocr_gradio, "RESULTS_DIR", tmp_path / "기본")
    monkeypatch.setattr(ocr_gradio.storage_manager, "page_file_path",
                        lambda p: tmp_path / ("없음" if p.stem == "쪽원문없음" else "가.md"))
    monkeypatch.setattr(agy_enrich, "set_cache", lambda mds: None)
    monkeypatch.setattr(figure_enrich, "plan", lambda p: {"targets": 4, "to_send": 2, "pdf": True, "skip": ""})
    saved = {}
    monkeypatch.setattr(ocr_gradio.config, "save", saved.update)
    return tmp_path, saved


def _cache(folder, *names):
    for n in names:
        c = figure_enrich.cache_path(folder / n)
        c.parent.mkdir(parents=True, exist_ok=True)
        c.write_text("{}", encoding="utf-8")


def test_list_shows_enrichable_books_of_the_chosen_folder(results):
    folder, _ = results
    assert ocr_gradio._enrich_choices(str(folder)) == ["가.md", "나.md", "다.md"]


def test_chosen_folder_is_remembered_on_this_pc_only(results):
    """마지막 실행 폴더(F:)로 되돌아가던 칸 — 고른 폴더를 PC 전용 설정에 남긴다."""
    folder, saved = results
    ocr_gradio._enrich_set_dir(f'"{folder}"')
    assert saved == {"enrich_dir": str(folder)}
    ocr_gradio._enrich_set_dir("")
    assert saved == {"enrich_dir": ""}
    assert {"enrich_dir", "enrich_out_dir"} <= ocr_gradio.config._LOCAL_KEYS


def test_unenriched_pick_skips_finished_but_keeps_partly_done_books(results, monkeypatch):
    folder, _ = results
    _cache(folder, "가.md", "나.md")
    monkeypatch.setattr(figure_enrich, "plan", lambda p: {"targets": 4, "to_send": 2 if p.name == "가.md" else 0,
                                                          "pdf": True, "skip": ""})
    assert ocr_gradio._enrich_unenriched(str(folder)) == ["가.md", "다.md"]


def test_selecting_counts_pages_to_send(results):
    assert "책 2권 · 4쪽" in ocr_gradio._enrich_count(str(results[0]), ["가.md", "나.md"])


@pytest.mark.parametrize("names, want", [(["나.md"], ["나.md"]), ([], [""])])
def test_run_sends_selection_or_whole_folder(results, monkeypatch, names, want):
    folder, saved = results
    got = []
    monkeypatch.setattr(agy_enrich, "launch", lambda paths, model, out: got.append((paths, model, out)) or "시작했습니다")
    monkeypatch.setattr(agy_enrich, "phase", lambda: "run")
    monkeypatch.setattr(agy_enrich, "status_text", lambda: "표")
    out_dir = str(folder / "저장")
    view = ocr_gradio._enrich_start(str(folder), names, out_dir, "auto")
    assert got == [([str(folder / n) for n in want], "auto", out_dir)]
    assert "시작했습니다" in view[0] and saved["enrich_model"] == "auto"


def test_relative_out_folder_is_refused(results, monkeypatch):
    monkeypatch.setattr(agy_enrich, "launch", lambda *a, **k: pytest.fail("시작하면 안 된다"))
    assert "전체 경로" in ocr_gradio._enrich_start(str(results[0]), [], "저장", "auto")[0]


@pytest.mark.parametrize("phase, on", [       # 실행 · 일시 멈춤 · 이어서 하기 · 중지
    ("none", (1, 0, 0, 0)), ("run", (0, 1, 0, 1)), ("pausing", (0, 0, 1, 1)), ("paused", (0, 0, 1, 1)),
    ("stopping", (0, 0, 0, 0)), ("stopped", (1, 0, 1, 0)), ("done", (1, 0, 0, 0))])
def test_only_usable_buttons_are_on(monkeypatch, phase, on):
    monkeypatch.setattr(agy_enrich, "phase", lambda: phase)
    monkeypatch.setattr(agy_enrich, "status_text", lambda: "표")
    assert tuple(int(b["interactive"]) for b in ocr_gradio._enrich_view()[1:]) == on
