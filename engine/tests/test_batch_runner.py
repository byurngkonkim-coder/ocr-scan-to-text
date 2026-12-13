"""② 일괄 처리 대기열 — 차례 처리·중단·① 탭 처리와 겹치지 않기·01_입력 목록."""
import time
from pathlib import Path

import pytest

import batch_runner as br
from core import config

ocr_gradio = pytest.importorskip("ocr_gradio")


def _join_workers():
    for w in list(br._workers):
        w.join(timeout=5)


@pytest.fixture(autouse=True)
def _clean_queue(monkeypatch):
    br.stop()
    _join_workers()
    br._jobs.clear()
    br._stop.clear()
    br.direct_running.clear()
    monkeypatch.setattr(config, "get_batch_workers", lambda: 1)
    yield
    br.stop()
    _join_workers()
    br._jobs.clear()


def _fake_process(order, delay=0.0):
    def process_full(file_obj, *args, progress=None, **kwargs):
        order.append(file_obj.name)
        yield ("", "정제 1/2 구간", "", None, None, None)
        time.sleep(delay)
        yield ("", "완료", "", f"{file_obj.name}.txt", None, None)
    return process_full


def _wait_idle(timeout=60):
    # 끝나면 바로 빠져나온다 — 상한만 넉넉히. 5초는 다른 작업(표 추출·재처리)과 겹치면 Kiwi 로드가 늦어
    # 의심 목록 저장 전에 끝나 버려 거짓 실패가 났다(2026-11-07 전체 테스트 2회)
    end = time.time() + timeout
    while br.busy() and time.time() < end:
        time.sleep(0.05)


def test_files_processed_in_order_and_marked_done(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process(order))
    a, b = tmp_path / "a.pdf", tmp_path / "b.pdf"
    assert br.submit([a, b], ("kor+eng",), {"cleanup": True}) == 2
    _wait_idle()
    assert order == [str(a), str(b)]
    assert [j.state for j in br._jobs] == ["완료", "완료"]
    assert br._jobs[0].result == f"{a}.txt"


@pytest.mark.parametrize("ext", [".txt", ".md"])
def test_suspect_list_saved_next_to_result(monkeypatch, tmp_path, ext):
    # 결과를 저장하면 의심 목록도 02_결과/_의심목록/ 에 남는다(intent 2026-10-17)
    # .md — 텍스트 레이어 PDF 결과가 .md 로 나와 목록이 빠졌다(2026-11-06)
    from core import typo_suspects
    result = tmp_path / f"책A{ext}"
    result.write_text("걷모습만 보고", encoding="utf-8")

    def process_full(file_obj, *args, progress=None, **kwargs):
        yield ("", "완료", "", str(result), None, None)

    saved = []
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    monkeypatch.setattr(typo_suspects, "save", lambda p: (saved.append(p), (p.parent / "x.tsv", 3))[1])
    br.submit([tmp_path / "책A.pdf"], ("kor+eng",), {"cleanup": True})
    _wait_idle()
    assert saved == [result]
    assert br._jobs[0].state == "완료"
    assert "의심 3곳" in br._jobs[0].detail


@pytest.mark.parametrize("ext", [".txt", ".md"])
def test_josa_confusion_fixed_in_result(monkeypatch, tmp_path, ext):
    # 조사 계열 OCR 혼동(비밀올→비밀을)은 결과에 바로 고친다 — 의심 목록 전에(사용자 결정 2026-11-06)
    from core import spacing, typo_suspects
    if not spacing.is_available():
        pytest.skip("kiwipiepy 미설치")
    result = tmp_path / f"책A{ext}"
    result.write_text("성공의 비밀올 알 수 있다\n내일 친구가 올 거야.", encoding="utf-8")

    def process_full(file_obj, *args, progress=None, **kwargs):
        yield ("", "완료", "", str(result), None, None)

    seen = []
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    monkeypatch.setattr(typo_suspects, "save",
                        lambda p: (seen.append(p.read_text(encoding="utf-8")), (p.parent / "x.tsv", 0))[1])
    br.submit([tmp_path / "책A.pdf"], ("kor+eng",), {"cleanup": True})
    _wait_idle()
    assert result.read_text(encoding="utf-8") == "성공의 비밀을 알 수 있다\n내일 친구가 올 거야."
    assert seen == [result.read_text(encoding="utf-8")]      # 목록은 고친 본문으로
    assert "조사 자동 교정 1곳" in br._jobs[0].detail and br._jobs[0].state == "완료"


def test_suspect_list_failure_does_not_fail_job(monkeypatch, tmp_path):
    from core import typo_suspects
    result = tmp_path / "책A.txt"
    result.write_text("본문", encoding="utf-8")

    def process_full(file_obj, *args, progress=None, **kwargs):
        yield ("", "완료", "", str(result), None, None)

    def boom(p):
        raise RuntimeError("kiwi")
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    monkeypatch.setattr(typo_suspects, "save", boom)
    br.submit([tmp_path / "책A.pdf"], ("kor+eng",), {"cleanup": True})
    _wait_idle()
    assert br._jobs[0].state == "완료"


def test_batch_never_uses_vision_fallback(monkeypatch, tmp_path):
    # 일괄 처리는 로컬 전용 — 화면에서 폴백을 켜 둬도 API 다시 읽기를 끈다(사용자 설계원칙 2026-10-18)
    seen = []

    def process_full(file_obj, *args, progress=None, **kwargs):
        seen.append(args)
        yield ("", "완료", "", None, None, None)
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    args = ("kor+eng", "txt", False, False, True, False, 0, "", "RapidOCR 우선")
    br.submit([tmp_path / "책A.pdf"], args, {"cleanup": True})
    _wait_idle()
    assert seen[0][br.NO_FALLBACK_ARG] is True
    assert seen[0][:3] == args[:3] and seen[0][4:] == args[4:]


def test_review_log_noted_in_detail(monkeypatch, tmp_path):
    # 처리 중 남긴 검수기록이 있으면 ② 상세에 위치를 알린다(intent 2026-10-18 정제 순서 5단계)
    from core import typo_suspects
    result = tmp_path / "책A.txt"
    result.write_text("본문", encoding="utf-8")
    (tmp_path / "_검수기록").mkdir()
    (tmp_path / "_검수기록" / "책A.txt").write_text("기록", encoding="utf-8")

    def process_full(file_obj, *args, progress=None, **kwargs):
        yield ("", "완료", "", str(result), None, None)
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    monkeypatch.setattr(typo_suspects, "save", lambda p: (p, 0))
    br.submit([tmp_path / "책A.pdf"], ("kor+eng",), {"cleanup": True})
    _wait_idle()
    assert br._jobs[0].state == "완료"
    assert "검수기록: _검수기록/책A.txt" in br._jobs[0].detail


def test_suspect_subfolder_is_not_a_result(monkeypatch, tmp_path):
    inp, out = tmp_path / "in", tmp_path / "out"
    inp.mkdir(); out.mkdir()
    (inp / "책A.pdf").write_bytes(b"%PDF")
    (out / "_의심목록").mkdir()
    (out / "_의심목록" / "책A.tsv").write_text("")
    monkeypatch.setattr("core.storage_manager.load_history", lambda: [])
    monkeypatch.setattr(br, "_file_kind", lambda p: (1, "스캔"))
    assert br.list_inputs(out, inp)[0]["status"] == "미처리"


def test_same_file_not_queued_twice(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process([], delay=0.3))
    a = tmp_path / "a.pdf"
    br.submit([a], (), {})
    assert br.submit([a], (), {}) == 0


def test_stop_cancels_waiting_jobs(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process([], delay=0.5))
    br.submit([tmp_path / "a.pdf", tmp_path / "b.pdf"], (), {})
    time.sleep(0.1)
    br.stop()
    _join_workers()
    assert [j.state for j in br._jobs] == ["중단", "취소"]


def test_waits_while_tab1_is_processing(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process(order))
    br.direct_running.set()
    br.submit([tmp_path / "a.pdf"], (), {})
    time.sleep(0.3)
    assert order == []                      # ① 탭 처리가 끝나기 전엔 시작하지 않는다
    br.direct_running.clear()
    _join_workers()
    assert order == [str(tmp_path / "a.pdf")]


def test_two_files_processed_at_the_same_time(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "get_batch_workers", lambda: 2)
    order = []
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process(order, delay=0.5))
    t0 = time.time()
    br.submit([tmp_path / "a.pdf", tmp_path / "b.pdf", tmp_path / "c.pdf"], (), {})
    _wait_idle()
    took = time.time() - t0
    assert sorted(order) == sorted(str(tmp_path / n) for n in ("a.pdf", "b.pdf", "c.pdf"))
    assert all(j.state == "완료" for j in br._jobs)
    assert took < 1.4          # 차례로면 1.5초+, 둘씩이면 약 1.0초


def test_file_added_while_one_runs_starts_at_once(monkeypatch, tmp_path):
    """작업자 2개 — 한 건 처리 중에 넣은 파일도 바로 시작한다(대기 수만 세면 차례로 밀렸다, Gemini 검토 2026-12-13)."""
    monkeypatch.setattr(config, "get_batch_workers", lambda: 2)
    order = []
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process(order, delay=0.8))
    br.submit([tmp_path / "a.pdf"], (), {})
    time.sleep(0.2)
    br.submit([tmp_path / "b.pdf"], (), {})
    time.sleep(0.3)
    assert [j.state for j in br._jobs] == ["처리 중", "처리 중"]


def test_same_file_twice_in_one_submit_queued_once(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process([], delay=0.3))
    a = tmp_path / "a.pdf"
    assert br.submit([a, a], (), {}) == 1


def test_resubmitted_file_waits_until_cancelled_run_ends(monkeypatch, tmp_path):
    """취소 직후 같은 파일을 다시 넣어도, 앞 실행이 멈추기 전에는 같은 파일을 둘이 함께 처리하지 않는다."""
    monkeypatch.setattr(config, "get_batch_workers", lambda: 2)
    live, most = [0], [0]

    def process_full(file_obj, *args, progress=None, **kwargs):
        live[0] += 1
        most[0] = max(most[0], live[0])
        try:
            for _ in range(6):
                time.sleep(0.1)
                yield ("", "구간", "", None, None, None)
            yield ("", "완료", "", f"{file_obj.name}.txt", None, None)
        finally:
            live[0] -= 1
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    a = tmp_path / "a.pdf"
    br.submit([a], (), {})
    time.sleep(0.15)
    br.cancel([br._jobs[0].id])
    br.submit([a], (), {})
    _wait_idle()
    assert most[0] == 1


def test_worker_leaving_after_stop_is_not_counted_as_alive(monkeypatch, tmp_path):
    """전체 중단으로 빠져나가는 작업자는 명단에서 빠진다 — 남아 있으면 곧 넣은 파일이 영원히 '대기'였다."""
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process([], delay=0.2))
    br.submit([tmp_path / "a.pdf"], (), {})
    time.sleep(0.05)
    br.stop()
    _join_workers()
    assert br._workers == []


def test_status_table_cuts_note_before_escaping(monkeypatch, tmp_path):
    j = br.Job(tmp_path / "a.pdf", (), {})
    j.state, j.detail = "실패", "가" * 138 + "&B"
    br._jobs.append(j)
    html_out = br.status_html()
    assert "가" * 138 + "&amp;B<" in html_out          # 자른 뒤 이스케이프 — '&a' 처럼 반쪽 기호가 남지 않는다


def test_list_inputs_marks_done_by_result_name(monkeypatch, tmp_path):
    inp, out = tmp_path / "in", tmp_path / "out"
    inp.mkdir()
    out.mkdir()
    (inp / "책A.png").write_bytes(b"x")
    (inp / "책B.png").write_bytes(b"x")
    (inp / "메모.docx").write_text("무시")
    (out / "20261005_120000_책A.txt").write_text("결과")
    monkeypatch.setattr(br, "INPUT_DIR", inp)
    monkeypatch.setattr(br, "_done_names", lambda d: (set(), [p.name for p in d.iterdir()]))
    rows = br.list_inputs(out)
    assert [(r["name"], r["status"]) for r in rows] == [("책A.png", "완료"), ("책B.png", "미처리")]
    assert "미처리" in br.choice_label(rows[1])


def test_partial_checkpoint_is_not_done(monkeypatch, tmp_path):
    # 실패한 실행이 남긴 빈 '_정제중' 복구본은 완료가 아니다(2026-10-17 일괄처리 실패 6건이 '완료'로 보임)
    inp, out = tmp_path / "in", tmp_path / "out"
    inp.mkdir()
    out.mkdir()
    for n in ("책A", "책B", "책C"):
        (inp / f"{n}.png").write_bytes(b"x")
    (out / "책A_정제중.txt").write_text("")
    (out / "책B_OCR중_20261017_010203.txt").write_text("")
    (out / "20261017_010203_책C.txt").write_text("결과")
    monkeypatch.setattr(br, "INPUT_DIR", inp)
    monkeypatch.setattr("core.storage_manager.load_history", lambda: [])
    rows = br.list_inputs(out)
    assert [(r["name"], r["status"]) for r in rows] == [
        ("책A.png", "미처리"), ("책B.png", "미처리"), ("책C.png", "완료")]


def test_list_inputs_includes_txt_for_cleanup_only(monkeypatch, tmp_path):
    inp, out = tmp_path / "in", tmp_path / "out"
    inp.mkdir()
    out.mkdir()
    (inp / "책C.txt").write_text("본문", encoding="utf-8")
    monkeypatch.setattr(br, "INPUT_DIR", inp)
    monkeypatch.setattr(br, "_done_names", lambda d: (set(), []))
    rows = br.list_inputs(out)
    assert [(r["name"], r["kind"]) for r in rows] == [("책C.txt", "텍스트(정제만)")]


def test_list_inputs_counts_pdf_pages_without_text_analysis(monkeypatch, tmp_path):
    # 목록은 쪽수만 센다 — 책 전체 글자 분석은 처리할 때 한다(533권 폴더의 첫 목록이 몇 분 걸렸다, 2026-11-11)
    import pymupdf
    inp = tmp_path / "in"
    inp.mkdir()
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    doc.save(inp / "책.pdf")
    doc.close()

    def boom(*a, **k):
        raise AssertionError("목록에서 글자 분석을 부르면 안 된다")

    monkeypatch.setattr("core.pdf_text_layer.analyze", boom)
    monkeypatch.setattr(br, "_done_names", lambda d: (set(), []))
    rows = br.list_inputs(tmp_path, inp)
    assert [(r["name"], r["pages"], r["kind"]) for r in rows] == [("책.pdf", 2, "PDF")]


def test_list_inputs_uses_chosen_folder(monkeypatch, tmp_path):
    default, chosen = tmp_path / "default", tmp_path / "chosen"
    default.mkdir()
    chosen.mkdir()
    (default / "기본.png").write_bytes(b"x")
    (chosen / "지정.png").write_bytes(b"x")
    monkeypatch.setattr(br, "INPUT_DIR", default)
    monkeypatch.setattr(br, "_done_names", lambda d: (set(), []))
    assert [r["name"] for r in br.list_inputs(tmp_path, chosen)] == ["지정.png"]
    assert [r["name"] for r in br.list_inputs(tmp_path)] == ["기본.png"]
    assert br.list_inputs(tmp_path, tmp_path / "없는폴더") == []


def test_default_input_dir_is_01_input():
    assert br.INPUT_DIR.name == "01_입력"


def test_text_pages_split_at_paragraphs():
    from ocr_gradio import _text_pages
    paras = [f"문단{i} " + "가" * 900 + "." for i in range(5)]
    pages = _text_pages("\n\n".join(paras), size=2000)
    assert len(pages) == 3                                   # 2+2+1 문단
    assert "\n\n".join(pages) == "\n\n".join(paras)          # 글자 손실 없음
    assert all(p.endswith(".") for p in pages)               # 문단 중간에서 자르지 않음


def test_partial_render_result_is_failure_not_done(monkeypatch, tmp_path):
    # 쪽 그리기 실패로 앞부분만 저장한 결과를 '완료'로 표시하던 것
    def process_full(file_obj, *args, progress=None, **kwargs):
        yield ("", "⚠ 부분 저장  |  전체 10p 중 3p까지만 처리 — 다시 처리해 주세요  |  OCR 처리 3p",
               "", f"{file_obj.name}_미완.txt", None, None)
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    br.submit([tmp_path / "a.pdf"], ("kor+eng",), {"cleanup": True})
    _wait_idle()
    job = br._jobs[0]
    assert job.state == "실패" and "3p까지만" in job.detail


def test_unfinished_result_is_not_done(monkeypatch, tmp_path):
    inp, out = tmp_path / "in", tmp_path / "out"
    inp.mkdir()
    out.mkdir()
    (inp / "책A.png").write_bytes(b"x")
    (out / "20261017_010203_책A_미완.txt").write_text("앞부분")
    monkeypatch.setattr(br, "INPUT_DIR", inp)
    monkeypatch.setattr("core.storage_manager.load_history", lambda: [])
    assert br.list_inputs(out)[0]["status"] == "미처리"


def test_batch_never_uses_paid_l3_correction(monkeypatch, tmp_path):
    # ① 고급 설정의 'L3 쪽마다 교정(Claude 유료)'을 켜 둔 채 일괄을 돌리면 쪽마다 유료 호출이 나갔다
    seen = []

    def process_full(file_obj, *args, progress=None, **kwargs):
        seen.append(args)
        yield ("", "완료", "", None, None, None)
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    args = ("kor+eng", "txt", False, False, True, True, 0, "", "RapidOCR 우선")
    br.submit([tmp_path / "책A.pdf"], args, {"cleanup": True})
    _wait_idle()
    assert seen[0][br.LLM_CORRECT_ARG] is False


def test_list_inputs_does_not_match_partial_names(monkeypatch, tmp_path):
    # '경영.pdf' 가 '…_경영전략.txt' 결과 때문에 '완료'로 보여 처리 대상에서 빠지던 것
    inp, out = tmp_path / "in", tmp_path / "out"
    inp.mkdir()
    out.mkdir()
    (inp / "경영.png").write_bytes(b"x")
    (inp / "경영전략.png").write_bytes(b"x")
    (out / "20261005_120000_경영전략.txt").write_text("결과")
    monkeypatch.setattr(br, "INPUT_DIR", inp)
    monkeypatch.setattr("core.storage_manager.load_history", lambda: [])
    monkeypatch.setattr(br, "_file_kind", lambda p: (1, "스캔"))
    rows = br.list_inputs(out)
    assert [(r["name"], r["status"]) for r in rows] == [("경영.png", "미처리"), ("경영전략.png", "완료")]


def test_margin_setting_changed_mid_batch_does_not_leak(monkeypatch, tmp_path):
    # ① 탭에서 처리 버튼을 누르면 여백 설정이 저장되는데, 돌고 있는 일괄 작업의 다음 쪽부터 바로 적용됐다
    seen = []
    state = {"on": False}
    monkeypatch.setattr(config, "load", lambda: {"enable_margin_filter": state["on"]})

    def process_full(file_obj, *args, progress=None, **kwargs):
        seen.append(config.get_enable_margin_filter())
        state["on"] = True                      # 작업 도중 ① 탭이 설정을 바꿈
        from concurrent.futures import ThreadPoolExecutor
        import contextvars
        with ThreadPoolExecutor(1) as ex:       # 쪽 읽기는 작업 스레드에서 돈다
            seen.append(ex.submit(contextvars.copy_context().run, config.get_enable_margin_filter).result())
        yield ("", "완료", "", None, None, None)
    monkeypatch.setattr(ocr_gradio, "process_full", process_full)
    br.submit([tmp_path / "a.pdf"], ("kor+eng",), {})
    _wait_idle()
    assert seen == [False, False]
    assert config.get_enable_margin_filter() is True       # 일괄 밖(① 탭)은 바뀐 설정을 그대로 쓴다


def test_stop_then_immediate_resubmit_still_stops_running_job(monkeypatch, tmp_path):
    # 중단 직후 다시 제출하면 submit 이 전체 중단 표시를 지워, 처리 중이던 책이 끝까지 돌았다(감사 23번)
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process([], delay=0.0))

    def slow(file_obj, *args, progress=None, **kwargs):
        for k in range(30):
            time.sleep(0.05)
            yield ("", f"{k}", "", None, None, None)
        yield ("", "완료", "", f"{file_obj.name}.txt", None, None)
    monkeypatch.setattr(ocr_gradio, "process_full", slow)
    a = tmp_path / "a.pdf"
    br.submit([a], ("kor+eng",), {})
    time.sleep(0.2)
    br.stop()
    assert br.submit([a], ("kor+eng",), {}) == 1          # 다시 넣은 것은 대기열에 들어간다
    _wait_idle(10)
    assert br._jobs[0].state == "중단"


def _held_queue(monkeypatch, tmp_path, names, order):
    # ① 탭 처리 중 표시로 작업자를 붙잡아 두고 대기 항목만 만든다
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process(order))
    br.direct_running.set()
    br.submit([tmp_path / n for n in names], (), {})
    return {j.path.name: j.id for j in br._jobs}


def _waiting_names():
    return [j.path.name for j in br._jobs if j.state == "대기"]


def test_to_front_runs_picked_jobs_next(monkeypatch, tmp_path):
    order = []
    ids = _held_queue(monkeypatch, tmp_path, ["a.pdf", "b.pdf", "c.pdf", "d.pdf"], order)
    assert br.to_front([ids["d.pdf"], ids["c.pdf"]]) == 2
    assert _waiting_names() == ["c.pdf", "d.pdf", "a.pdf", "b.pdf"]   # 고른 것끼리는 원래 순서
    br.direct_running.clear()
    _wait_idle()
    assert [Path(p).name for p in order] ==["c.pdf", "d.pdf", "a.pdf", "b.pdf"]


def test_move_up_and_down_among_waiting(monkeypatch, tmp_path):
    ids = _held_queue(monkeypatch, tmp_path, ["a.pdf", "b.pdf", "c.pdf"], [])
    br.move([ids["c.pdf"]], -1)
    assert _waiting_names() == ["a.pdf", "c.pdf", "b.pdf"]
    br.move([ids["a.pdf"], ids["c.pdf"]], +1)
    assert _waiting_names() == ["b.pdf", "a.pdf", "c.pdf"]
    assert br.move([ids["b.pdf"]], -1) == 0                          # 이미 맨 위


def test_cancel_only_picked(monkeypatch, tmp_path):
    ids = _held_queue(monkeypatch, tmp_path, ["a.pdf", "b.pdf", "c.pdf"], [])
    assert br.cancel([ids["b.pdf"]]) == 1
    assert [j.state for j in br._jobs] == ["대기", "취소", "대기"]


def test_retry_requeues_failed_at_end(monkeypatch, tmp_path):
    order = []
    ids = _held_queue(monkeypatch, tmp_path, ["a.pdf", "b.pdf"], order)
    br.cancel([ids["a.pdf"]])
    assert br.retry([ids["b.pdf"]]) == 0                             # 대기 중인 것은 다시 시도 대상 아님
    assert br.retry([ids["a.pdf"]]) == 1
    assert [(j.path.name, j.state) for j in br._jobs] == [("b.pdf", "대기"), ("a.pdf", "대기")]
    br.direct_running.clear()
    _wait_idle()
    assert [j.state for j in br._jobs] == ["완료", "완료"]


def test_queue_choices_number_waiting(monkeypatch, tmp_path):
    ids = _held_queue(monkeypatch, tmp_path, ["a.pdf", "b.pdf"], [])
    br.cancel([ids["a.pdf"]])
    labels = [lab for lab, _ in br.queue_choices()]
    assert labels == ["– 취소 · a.pdf", "· 대기 1번째 · b.pdf"]


def test_submit_while_last_worker_is_exiting_does_not_stall(monkeypatch, tmp_path):
    # 마지막 작업자가 '할 일 없음'으로 끝나는 틈에 submit 하면 새 작업자를 안 띄워 영원히 '대기'였다
    monkeypatch.setattr(ocr_gradio, "process_full", _fake_process([], delay=0.1))
    real = br._claim_job

    def slow_claim():
        job = real()
        if job is None:
            time.sleep(0.5)            # 끝나기 직전의 틈을 넓힌다
        return job
    monkeypatch.setattr(br, "_claim_job", slow_claim)
    br.submit([tmp_path / "a.pdf"], ("kor+eng",), {})
    time.sleep(0.3)                    # a 완료 → 작업자가 '할 일 없음' 틈에 있음
    br.submit([tmp_path / "b.pdf"], ("kor+eng",), {})
    _wait_idle(5)
    assert [j.state for j in br._jobs] == ["완료", "완료"]
