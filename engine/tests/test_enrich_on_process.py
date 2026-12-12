"""① 처리하기 끝에 표·도식 보강을 잇는다(선택 칸을 켰을 때만). ② 일괄 처리는 거치지 않는다(로컬 전용)."""
from types import SimpleNamespace

import pytest

import batch_runner as br

ocr_gradio = pytest.importorskip("ocr_gradio")
figure_enrich = ocr_gradio.figure_enrich

_ROW = {"name": "x", "targets": 3, "sent": 2, "done": [5, 6], "failed": {7: "분량"}, "skipped": {}, "status": "완료",
        "backup": None}


def _env(monkeypatch, tmp_path, out="책.md", key=True):
    calls = []
    md = tmp_path / out
    md.write_text("[p.1]\n본문\n", encoding="utf-8")

    def fake_full(file_obj, *rest, **kw):
        yield ("bar", "✅ 완료", "본문", str(md), None, None)

    def fake_enrich(md_path, **kw):
        calls.append((md_path, kw.get("pdf")))
        kw["progress"](1, 2)
        return dict(_ROW)

    monkeypatch.setattr(ocr_gradio, "process_full", fake_full)
    monkeypatch.setattr(br, "busy", lambda: False)
    monkeypatch.setattr(figure_enrich, "enrich", fake_enrich)
    monkeypatch.setattr(figure_enrich, "_load", lambda p: ([], {"source": "책.pdf"}, ""))
    monkeypatch.setattr(figure_enrich.gemini_vision, "is_available", lambda: key)
    br.direct_running.clear()
    return md, calls


def _run(files, **kw):
    return list(ocr_gradio.process_full_or_queue(files, "kor", "md", False, False, False, False, 0, "",
                                                 "RapidOCR 우선", progress=lambda *a, **k: None, **kw))


def test_enrich_runs_after_processing_when_checked(monkeypatch, tmp_path):
    md, calls = _env(monkeypatch, tmp_path)
    up = tmp_path / "책.pdf"
    outs = _run([SimpleNamespace(name=str(up))], enrich=True)
    assert calls == [(md, up)]                       # 올린 파일을 원본으로 넘긴다(입력 폴더에 없어도 된다)
    final = outs[-1]
    assert final[3] == str(md) and "✅ 완료" in final[1]
    assert "보강 2쪽" in final[1] and "구글 전송 2쪽" in final[1] and "불합격 1쪽" in final[1]
    assert not br.direct_running.is_set()


def test_enrich_off_by_default(monkeypatch, tmp_path):
    md, calls = _env(monkeypatch, tmp_path)
    outs = _run([SimpleNamespace(name=str(tmp_path / "책.pdf"))])
    assert calls == [] and outs[-1][1] == "✅ 완료"


def test_txt_result_and_missing_key_are_skipped_with_a_note(monkeypatch, tmp_path):
    md, calls = _env(monkeypatch, tmp_path, out="책.txt")
    assert "md 일 때만" in _run([SimpleNamespace(name="책.pdf")], enrich=True)[-1][1]
    md, calls2 = _env(monkeypatch, tmp_path, key=False)
    assert "API 키" in _run([SimpleNamespace(name="책.pdf")], enrich=True)[-1][1]
    assert calls == [] and calls2 == []


def test_queued_files_are_not_enriched(monkeypatch, tmp_path):
    """대기열(② 일괄)로 넘어간 파일에는 보강 설정이 따라가지 않는다 — 일괄은 로컬 전용."""
    md, calls = _env(monkeypatch, tmp_path)
    sent = []
    monkeypatch.setattr(br, "busy", lambda: True)
    monkeypatch.setattr(br, "submit", lambda paths, args, kwargs: sent.append((args, kwargs)) or 1)
    outs = _run([SimpleNamespace(name="책.pdf")], enrich=True)
    assert calls == [] and "enrich" not in sent[0][1] and True not in sent[0][0][-3:]
    assert "보강을 하지 않습니다" in outs[-1][1]


def test_enrich_failure_keeps_the_finished_result(monkeypatch, tmp_path):
    md, calls = _env(monkeypatch, tmp_path)
    monkeypatch.setattr(figure_enrich, "enrich", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("끊김")))
    final = _run([SimpleNamespace(name="책.pdf")], enrich=True)[-1]
    assert final[3] == str(md) and "✅ 완료" in final[1] and "실패 — RuntimeError: 끊김" in final[1]
