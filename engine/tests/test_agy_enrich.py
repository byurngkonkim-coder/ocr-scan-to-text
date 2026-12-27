"""Antigravity 책별·분할 보강(tools/agy_enrich.py, 2026-12-13) — 가짜 Antigravity 로 시험.
지켜야 할 것: 받은 글은 쪽 번호로 나눠 그 쪽에만 끼운다, 불합격 쪽은 한 쪽씩 한 번 더, 답 파일이 있으면 다시 보내지 않는다."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import test_figure_enrich as T
from tools import agy_enrich


@pytest.fixture(autouse=True)
def _keep_cache_dir(monkeypatch):
    """set_cache 가 바꾼 보관 폴더를 되돌린다 — 남으면 뒤의 시험이 실제 02_결과/_재처리 에 쓴다."""
    monkeypatch.setattr(agy_enrich.fe, "CACHE_DIR", agy_enrich.fe.CACHE_DIR)


def test_bundles_split_one_book_by_size():
    assert agy_enrich.bundles([3, 5, 8, 9, 12], 2) == [[3, 5], [8, 9], [12]]
    assert agy_enrich.bundles([], 10) == []


def test_split_answer_by_page_id():
    text = "=== p6 ===\n```markdown\n여섯째 쪽\n```\n=== p7 ===\n일곱째 쪽\n=== p99 ===\n묶음에 없는 쪽\n\n[conversation: abc]"
    assert agy_enrich.split_answer(text, [6, 7]) == {6: "여섯째 쪽", 7: "일곱째 쪽"}


def _tool_env(tmp_path, monkeypatch, answers):
    md, _ = T._env(tmp_path, monkeypatch, [])
    monkeypatch.setattr(agy_enrich, "_save_images", lambda src, nos, work, name, at: {n: work / f"{name}_p{n}.png" for n in nos})
    asked = []

    def ask(q, model):
        asked.append(q.read_text(encoding="utf-8"))
        return answers.pop(0)
    return md, asked, ask


def test_book_is_enriched_from_bundle_answer(tmp_path, monkeypatch):
    md, asked, ask = _tool_env(tmp_path, monkeypatch, [f"=== p6 ===\n{T._G6}\n"])
    row = agy_enrich.run_book(md, size=10, ask=ask, work_root=tmp_path / "작업", backup_dir=tmp_path / "백업")
    assert row["보낼"] == 1 and row["합격"] == 1 and not row["불합격"]
    out = md.read_text(encoding="utf-8")
    assert T._TABLE in out and T._S7 in out and T._S5 in out       # 대상 쪽만 바뀌고 이웃 쪽은 그대로
    assert "p6" in asked[0] and "이미지:" in asked[0] and "01_p6.png" in asked[0]
    assert (tmp_path / "백업" / md.name).exists()
    again = agy_enrich.run_book(md, size=10, ask=ask, work_root=tmp_path / "작업")
    assert again["보낼"] == 0 and len(asked) == 1                    # 받아 둔 쪽은 다시 보내지 않는다


def test_failed_page_is_sent_again_alone(tmp_path, monkeypatch):
    md, asked, ask = _tool_env(tmp_path, monkeypatch, ["=== p6 ===\n짧음\n", f"=== p6 ===\n{T._G6}\n"])
    row = agy_enrich.run_book(md, size=10, ask=ask, work_root=tmp_path / "작업", backup_dir=tmp_path / "백업")
    assert len(asked) == 2 and row["합격"] == 1 and not row["불합격"]
    assert T._TABLE in md.read_text(encoding="utf-8")


def test_failed_twice_leaves_page_untouched(tmp_path, monkeypatch):
    md, asked, ask = _tool_env(tmp_path, monkeypatch, ["=== p6 ===\n짧음\n", "=== p6 ===\n또 짧음\n"])
    row = agy_enrich.run_book(md, size=10, ask=ask, work_root=tmp_path / "작업", backup_dir=tmp_path / "백업")
    assert row["합격"] == 0 and 6 in row["불합격"]
    assert md.read_text(encoding="utf-8") == T._MD


def test_saved_answer_is_reused_without_asking(tmp_path, monkeypatch):
    """도중에 멈춘 뒤 다시 돌리면 답 파일이 있는 묶음은 보내지 않고 그 답으로 끼운다."""
    md, asked, ask = _tool_env(tmp_path, monkeypatch, [])
    work = tmp_path / "작업" / md.stem
    work.mkdir(parents=True)
    (work / "01.json").write_text("[6]", encoding="utf-8")
    (work / "01.md").write_text(f"=== p6 ===\n{T._G6}\n", encoding="utf-8")
    row = agy_enrich.run_book(md, size=10, ask=ask, work_root=tmp_path / "작업", backup_dir=tmp_path / "백업")
    assert asked == [] and "1쪽 살림" in row["상태"] and T._TABLE in md.read_text(encoding="utf-8")


def test_long_prompt_is_split_in_half(tmp_path, monkeypatch):
    """질문이 Windows 명령줄 한계를 넘으면 WinError 206 — 묶음을 반으로 나눠 보낸다(2026-12-14 17건)."""
    monkeypatch.setattr(agy_enrich, "MAX_PROMPT", 20)
    monkeypatch.setattr(agy_enrich, "_save_images", lambda src, nos, work, name, at: {n: n for n in nos})
    monkeypatch.setattr(agy_enrich, "prompt", lambda imgs, nos, hints: "x" * 8 * len(nos))
    asked = []

    def ask(q, model):
        asked.append(q.name)
        nos = [int(n) for n in __import__("json").loads(q.with_name(q.name.replace("_질문.md", ".json")).read_text())]
        return "".join(f"=== p{n} ===\n본문{n}\n" for n in nos)
    got = agy_enrich._send(tmp_path, "01", None, [1, 2, 3, 4], {}, ask, "flash")
    assert sorted(got) == [1, 2, 3, 4] and len(asked) == 2
    again = agy_enrich._send(tmp_path, "01", None, [1, 2, 3, 4], {}, ask, "flash")
    assert sorted(again) == [1, 2, 3, 4] and len(asked) == 2        # 나눠 받은 답도 다시 쓴다


# ── 대시보드 연계(2026-12-13): 실행 버튼은 따로 도는 프로그램을 띄우고, 진행 표는 그 로그를 읽는다 ──

def test_skipped_book_is_not_counted_as_sent(tmp_path):
    log = tmp_path / "l.log"
    log.write_text("a.md — 보낼 22쪽 · 묶음 3 · 합격 0 · 불합격 0 · 건너뜀 — 원본 PDF 를 찾지 못함 · 0초\n", encoding="utf-8")
    p = agy_enrich.progress_of(log, 1)
    assert (p["끝난 책"], p["보낸 책"], p["보낸 쪽"]) == (1, 0, 0)


LOG = """a.md — 보낼 0쪽 · 묶음 0 · 합격 0 · 불합격 0 · 건너뜀 — 쪽 원문 파일 없음 · 0초
b.md — 보낼 14쪽 · 묶음 1 · 합격 14 · 불합격 0 · 끼움 14쪽 · 153초
c.md — 오류(1/3): 60분 안에 답이 없음
c.md — 보낼 20쪽 · 묶음 1 · 합격 18 · 불합격 2 · 끼움 18쪽 · 300초
"""


def test_progress_counts_finished_books_from_log(tmp_path):
    log = tmp_path / "x.log"
    log.write_text(LOG, encoding="utf-8")
    p = agy_enrich.progress_of(log, total=10)
    assert (p["끝난 책"], p["전체 책"], p["보낸 책"], p["보낸 쪽"], p["합격"], p["불합격"], p["오류"]) == \
        (3, 10, 2, 34, 32, 2, 1)


def test_launch_refuses_while_running(tmp_path, monkeypatch):
    monkeypatch.setattr(agy_enrich, "STATE", tmp_path / "s.json")
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: True)
    agy_enrich.STATE.write_text('{"pid": 5, "log": "x.log", "total": 1}', encoding="utf-8")
    started = []
    monkeypatch.setattr(agy_enrich.subprocess, "Popen", lambda *a, **k: started.append(a))
    assert "이미" in agy_enrich.launch([str(tmp_path)])
    assert not started


def test_running_is_none_when_process_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(agy_enrich, "STATE", tmp_path / "s.json")
    assert agy_enrich.running() is None
    agy_enrich.STATE.write_text('{"pid": 5, "log": "x.log", "total": 1}', encoding="utf-8")
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: False)
    assert agy_enrich.running() is None


def test_bundles_share_one_conversation_up_to_page_cap(tmp_path, monkeypatch):
    """묶음마다 새 대화창을 열지 않는다 — 한 대화에 CONV_PAGES 쪽까지 이어 보내고, 넘으면 새 대화(사용자 요청 2026-12-13)."""
    import json as _j
    calls = []

    class Fake:
        ADVISOR_NOTE = ""

        def agentapi(self, cmd, *args):
            calls.append(cmd)
            return _j.dumps({"response": {"newConversation": {"conversationId": f"c{len(calls)}"}}})

        def steps(self, conv, name="transcript.jsonl"):
            return [{}], 0

        def reply_if_done(self, conv, base, followup, now):
            return "답"

    monkeypatch.setattr(agy_enrich, "_agy", lambda: Fake())
    monkeypatch.setattr(agy_enrich, "_archive", lambda agy, conv: None)
    monkeypatch.setattr(agy_enrich.time, "sleep", lambda s: None)
    monkeypatch.setattr(agy_enrich, "CONV_PAGES", 60)
    agy_enrich._CONV.clear()
    q = tmp_path / "q.md"
    q.write_text("".join(f"--- 쪽 ID: p{n} ---\n" for n in range(30)), encoding="utf-8")
    for _ in range(3):
        agy_enrich.ask_agy(q, "flash")
    assert calls == ["new-conversation", "send-message", "new-conversation"]


def _stalling(tmp_path, monkeypatch, last_steps):
    """대화마다 마지막 단계를 정해 둔 가짜 앱 — 시계는 sleep 만큼만 간다."""
    import json as _j
    clock, calls = [1000.0], []

    class Fake:
        ADVISOR_NOTE = ""

        def agentapi(self, cmd, *args):
            calls.append(cmd)
            return _j.dumps({"response": {"newConversation": {"conversationId": calls.count("new-conversation") - 1}}})

        def steps(self, conv, name="transcript.jsonl"):
            return [last_steps[conv]], 1000.0

        def reply_if_done(self, conv, base, followup, now):
            return "답" if now - 1000 >= last_steps[conv].get("답", 1e9) else None

    monkeypatch.setattr(agy_enrich, "_agy", lambda: Fake())
    monkeypatch.setattr(agy_enrich, "_archive", lambda agy, conv: calls.append(f"보관 {conv}"))
    monkeypatch.setattr(agy_enrich, "_stop_asked", lambda: False)
    monkeypatch.setattr(agy_enrich.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(agy_enrich.time, "time", lambda: clock[0])
    agy_enrich._CONV.clear()
    q = tmp_path / "q.md"
    q.write_text("--- 쪽 ID: p1 ---\n", encoding="utf-8")
    return q, calls, clock


_HUNG = {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command"}]}


def test_conversation_hung_on_a_command_is_dropped_and_resent(tmp_path, monkeypatch):
    """명령은 앱 안에서 1~17분씩 묶인다 — 부르는 순간 끊고(보관하면 남은 명령도 풀린다) 새 대화로 다시 보낸다."""
    q, calls, clock = _stalling(tmp_path, monkeypatch, [_HUNG, {"답": 0}])
    assert agy_enrich.ask_agy(q, "flash").startswith("답")
    assert calls == ["new-conversation", "보관 0", "new-conversation", "보관 1"] and clock[0] - 1000 < 10


def test_text_before_a_command_is_not_taken_as_the_answer(tmp_path, monkeypatch):
    """"파일을 확인하겠습니다" 하고 명령을 부르면 그 안내 글이 답으로 잡힐 수 있다."""
    q, calls, _ = _stalling(tmp_path, monkeypatch, [{**_HUNG, "답": 0}, {"답": 0}])
    agy_enrich.ask_agy(q, "flash")
    assert calls.count("new-conversation") == 2


def test_silent_image_reading_is_dropped_after_a_while(tmp_path, monkeypatch):
    q, calls, clock = _stalling(tmp_path, monkeypatch, [{"tool_calls": [{"name": "read_file"}]}, {"답": 0}])
    agy_enrich.ask_agy(q, "flash")
    assert calls[:2] == ["new-conversation", "보관 0"] and 110 < clock[0] - 1000 < 140


def test_archive_failure_does_not_lose_the_answer(tmp_path):
    import types
    (tmp_path / "daemon").mkdir()
    (tmp_path / "daemon" / "hub_1.json").write_text('{"httpPort": 9, "csrfToken": "x"}', encoding="utf-8")
    agy_enrich._archive(types.SimpleNamespace(AG=tmp_path), "c")      # 받을 곳 없음 — 예외 없이 지나간다


def test_prompt_ends_with_the_no_command_rule(tmp_path):
    """머리에만 적으면 그림을 몇 장 열다 말고 목록 명령을 부른다 — 맨 끝에 있어야 한다."""
    text = agy_enrich.prompt({1: tmp_path / "a.png"}, [1], {1: "글"})
    assert "run_command" in text.split("규칙:")[1][-200:] and "1개를 모두 연 뒤" in text


def test_two_hung_conversations_give_up(tmp_path, monkeypatch):
    q, calls, _ = _stalling(tmp_path, monkeypatch, [_HUNG, _HUNG])
    with pytest.raises(RuntimeError, match="명령"):
        agy_enrich.ask_agy(q, "flash")
    assert calls.count("new-conversation") == 2 and "flash" not in agy_enrich._CONV
    assert "보관 1" in calls


def test_long_silent_writing_is_not_dropped(tmp_path, monkeypatch):
    """긴 답은 다 쓸 때까지 기록이 안 바뀐다(실측 최대 28분) — 멈춘 것으로 보지 않는다."""
    q, calls, _ = _stalling(tmp_path, monkeypatch, [{"type": "GENERIC", "답": 1700}])
    assert agy_enrich.ask_agy(q, "flash").startswith("답") and calls == ["new-conversation", "보관 0"]


# ── 2026-12-19: 팝업 창·버려진 답·멈춤과 재개·모델 ──

def test_page_mark_written_as_id_is_accepted():
    """모델이 '=== 쪽 ID: p65 ===' 로 쓴 답 765쪽을 통째로 버렸다."""
    text = "=== 쪽 ID: p6 ===\n여섯째\n## === p7 도식 ===\n일곱째\n=== 구분선 ===\n계속"
    assert agy_enrich.split_answer(text, [6, 7]) == {6: "여섯째", 7: "일곱째\n=== 구분선 ===\n계속"}


def test_answers_kept_under_another_bundle_are_used(tmp_path, monkeypatch):
    """묶음 크기가 바뀌어 쪽 목록이 달라도, 받아 둔 답에 있는 쪽은 다시 보내지 않는다."""
    md, asked, ask = _tool_env(tmp_path, monkeypatch, [])
    work = tmp_path / "작업" / md.stem
    work.mkdir(parents=True)
    (work / "03.json").write_text("[5, 6, 7]", encoding="utf-8")
    (work / "03.md").write_text(f"=== 쪽 ID: p6 ===\n{T._G6}\n", encoding="utf-8")
    row = agy_enrich.run_book(md, ask=ask, work_root=tmp_path / "작업", backup_dir=tmp_path / "백업")
    assert asked == [] and "1쪽 살림" in row["상태"] and T._TABLE in md.read_text(encoding="utf-8")


def _models(tmp_path, monkeypatch, answers, model="auto"):
    md, _ = T._env(tmp_path, monkeypatch, [])
    used = []

    def ask(q, m):
        used.append(m)
        return f"=== p6 ===\n{answers.pop(0)}\n"
    agy_enrich.run_book(md, model=model, ask=ask)
    return md, used, ask


_DIA = T._G6.replace(T._TABLE, T._TABLE + "\n\n[도식]\n수출 → 수입\n\n[연결]\n수출 -> 수입")


def test_auto_model_uses_the_better_model_only_for_diagrams(tmp_path, monkeypatch):
    _, used, _ = _models(tmp_path, monkeypatch, [T._G6])
    assert used == [agy_enrich.LOW]


def test_auto_model_asks_diagram_page_again_and_only_once(tmp_path, monkeypatch):
    better = _DIA.replace("수출 -> 수입", "수출 -> 수입 : 신고")
    md, used, ask = _models(tmp_path, monkeypatch, [_DIA, better])
    assert used == [agy_enrich.LOW, agy_enrich.HIGH] and "신고" in md.read_text(encoding="utf-8")
    agy_enrich.run_book(md, ask=ask)
    assert len(used) == 2


def test_auto_model_keeps_first_answer_when_second_fails(tmp_path, monkeypatch):
    md, used, _ = _models(tmp_path, monkeypatch, [_DIA, "짧음"])
    assert len(used) == 2 and '["수출"]' in md.read_text(encoding="utf-8")


def test_page_beyond_the_pdf_does_not_fail_the_book(tmp_path, monkeypatch):
    """원본 PDF 에서 쪽이 빠진 책(실물: 창조적전환 228쪽 / PDF 226쪽) — 그 쪽만 불합격, 나머지는 그대로 한다."""
    md, asked, ask = _tool_env(tmp_path, monkeypatch, [])
    monkeypatch.setattr(agy_enrich, "page_map", lambda src, total: {n: n for n in range(1, 6)})
    row = agy_enrich.run_book(md, ask=ask, work_root=tmp_path / "작업")
    assert asked == [] and "원본 PDF 에 없는 쪽" in row["불합격"][6]


def test_book_with_unknown_removal_sends_nothing(tmp_path, monkeypatch):
    md, asked, ask = _tool_env(tmp_path, monkeypatch, [])
    monkeypatch.setattr(agy_enrich, "page_map", lambda src, total: None)
    row = agy_enrich.run_book(md, ask=ask, work_root=tmp_path / "작업")
    assert asked == [] and "기록이 없음" in row["불합격"][6]


def test_long_follow_up_is_split_before_the_app_truncates_it(tmp_path, monkeypatch):
    """이어 보내는 질문은 약 49KB 에서 뒤가 잘린다 — 한글은 글자 수가 아니라 바이트로 재야 걸린다."""
    monkeypatch.setattr(agy_enrich, "_save_images", lambda src, nos, work, name, at: {n: n for n in nos})
    sizes = []

    def ask(q, model):
        sizes.append(len(q.read_bytes()))
        return "답"
    agy_enrich._send(tmp_path, "01", None, [1, 2], {1: "가" * 9000, 2: "나" * 9000}, ask, "flash")
    assert len(sizes) == 2 and max(sizes) < agy_enrich.MAX_BYTES


@pytest.fixture
def control(tmp_path, monkeypatch):
    monkeypatch.setattr(agy_enrich, "CONTROL", tmp_path / "제어.txt")
    monkeypatch.setattr(agy_enrich, "STATE", tmp_path / "s.json")
    monkeypatch.setattr(agy_enrich, "ROOT", tmp_path)              # 실행 로그가 실제 _백업 에 빈 파일로 쌓였다
    monkeypatch.setattr(agy_enrich, "_WORKER", True)
    monkeypatch.setattr(agy_enrich, "ready", lambda: "")
    (tmp_path / "x.log").write_text(LOG, encoding="utf-8")
    import json
    agy_enrich.STATE.write_text(json.dumps({"pid": 5, "log": str(tmp_path / "x.log"), "total": 9, "paths": [str(tmp_path)],
                                            "model": "auto", "size": 10, "out": ""}), encoding="utf-8")
    return tmp_path


def test_pause_waits_and_resume_continues(control, monkeypatch, capsys):
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: True)
    agy_enrich.pause()
    assert agy_enrich.phase() == "pausing"
    naps = []

    def nap(sec):
        naps.append(sec)
        if len(naps) == 3:
            agy_enrich.resume()
    monkeypatch.setattr(agy_enrich.time, "sleep", nap)
    agy_enrich.gate()
    assert len(naps) == 3 and agy_enrich.phase() == "run"
    assert capsys.readouterr().out.split("\n")[:2] == ["[일시 멈춤]", "[다시 시작]"]


def test_stop_keeps_received_pages_in_the_book(control, monkeypatch):
    """중지하면 남은 묶음은 보내지 않고, 받은 쪽은 책에 넣은 뒤 끝낸다."""
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: True)
    box = control / "책"
    box.mkdir()
    md, _ = T._env(box, monkeypatch, [], figs=(6, 7))

    def ask(q, m):
        agy_enrich.stop()
        return f"=== p6 ===\n{T._G6}\n"
    row = agy_enrich.run_book(md, size=1, ask=ask)
    assert row["중지"] and row["합격"] == 1 and T._TABLE in md.read_text(encoding="utf-8")
    assert agy_enrich.phase() == "stopping"


def test_resume_after_stop_starts_the_same_job_again(control, monkeypatch):
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: False)
    assert agy_enrich.phase() == "stopped"
    got = []
    monkeypatch.setattr(agy_enrich, "launch", lambda *a: got.append(a) or "시작")
    agy_enrich.resume()
    assert got == [([str(control)], "auto", "")]


def test_launch_is_refused_when_the_app_is_closed(control, monkeypatch):
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: False)
    monkeypatch.setattr(agy_enrich, "ready", lambda: "앱이 꺼져 있습니다")
    monkeypatch.setattr(agy_enrich.subprocess, "Popen", lambda *a, **k: pytest.fail("띄우면 안 된다"))
    assert "꺼져" in agy_enrich.launch([str(control)])


def test_launched_program_opens_no_console_window(control, monkeypatch, tmp_path):
    """launch 가 쓰는 실행 조건으로 띄운 프로그램이 콘솔 프로그램을 불러도 보이는 창이 없어야 한다(2026-12-19 신고:
    DETACHED_PROCESS 를 함께 주어 묻고 답할 때마다 창이 떴다 사라졌다)."""
    monkeypatch.setattr(agy_enrich, "_alive", lambda pid: False)
    seen = {}

    class P:
        pid = 1
    real = subprocess.Popen
    monkeypatch.setattr(agy_enrich.subprocess, "Popen", lambda *a, **k: seen.update(k) or P())
    agy_enrich.launch([str(control)])
    inner = ("import ctypes; h = ctypes.windll.kernel32.GetConsoleWindow(); "
             "print(int(bool(h) and bool(ctypes.windll.user32.IsWindowVisible(h))))")
    outer = f"import subprocess, sys; print(subprocess.run([sys.executable, '-c', {inner!r}], capture_output=True, text=True).stdout)"
    out = real([sys.executable, "-c", outer], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
               creationflags=seen["creationflags"]).communicate(timeout=60)[0]
    assert out.strip() == "0"


# ── 2026-12-20: PDF중복제거기로 쪽을 지운 책 ──

def _removed(tmp_path, monkeypatch, now, *rows):
    d = tmp_path / "_백업" / "원본_중복페이지제거전_20261214"
    d.mkdir(parents=True)
    head = "파일\t원본쪽수\t결과쪽수\t삭제한쪽(원본기준)\t간지로 지운 쪽"
    (d / "중복페이지_제거기록.tsv").write_text("\n".join([head, *rows]), encoding="utf-8-sig")
    monkeypatch.setattr(agy_enrich.fe, "page_count", lambda pdf: now)
    return tmp_path / "책.pdf"


def test_removed_pages_shift_the_pdf_page(tmp_path, monkeypatch):
    """OCR 뒤 간지를 지운 책은 그 뒤 쪽이 한 쪽씩 밀린 그림을 보내 모두 불합격이었다(자주이기는제안서 437쪽 → 436쪽)."""
    src = _removed(tmp_path, monkeypatch, 7, "책.pdf\t10\t8\t3,7\t3", "다른책.pdf\t10\t9\t1\t", "책.pdf\t8\t7\t1\t1")
    at = agy_enrich.page_map(src, 10)
    assert at == {2: 1, 4: 2, 5: 3, 6: 4, 8: 5, 9: 6, 10: 7}      # 3·7 을 지운 뒤 남은 첫 쪽(1)을 또 지움


def test_untouched_pdf_keeps_page_numbers(tmp_path, monkeypatch):
    assert agy_enrich.page_map(_removed(tmp_path, monkeypatch, 3), 3) == {1: 1, 2: 2, 3: 3}


def test_unknown_removal_is_not_guessed(tmp_path, monkeypatch):
    assert agy_enrich.page_map(_removed(tmp_path, monkeypatch, 8, "책.pdf\t9\t8\t2\t2"), 10) is None


def test_page_map_matched_by_text_is_used_only_for_the_same_pdf(tmp_path, monkeypatch):
    """제거 기록이 없는 책은 글자를 대조해 둔 쪽 맞춤을 쓴다 — 그 뒤 PDF 쪽수가 또 바뀌었으면 쓰지 않는다."""
    src = _removed(tmp_path, monkeypatch, 3)
    monkeypatch.setattr(agy_enrich, "RESULTS", tmp_path)
    f = tmp_path / "_재처리" / "_표도식" / "_쪽맞춤" / "책.json"
    f.parent.mkdir(parents=True)
    f.write_text('{"total": 5, "now": 3, "at": {"1": 1, "4": 3}}', encoding="utf-8")
    assert agy_enrich.page_map(src, 5) == {1: 1, 4: 3}
    assert agy_enrich.page_map(src, 6) is None
    f.write_text('{"total": 5, "now": 2, "at": {"1": 1}}', encoding="utf-8")
    assert agy_enrich.page_map(src, 5) is None


def test_shifted_page_is_sent_again_with_the_right_image(tmp_path, monkeypatch):
    """밀린 그림으로 받아 둔 답·그림은 다시 쓰지 않는다."""
    drawn, asked = [], []
    monkeypatch.setattr(agy_enrich, "IMG_ROOT", tmp_path / "그림")
    monkeypatch.setattr(agy_enrich.fe, "_render", lambda src, n: drawn.append(n) or T.Image.new("RGB", (4, 4)))

    def ask(q, model):
        asked.append(q)
        return "=== p6 ===\n글\n"
    work = tmp_path / "작업"
    work.mkdir()
    for at in ({6: 6}, {6: 5}, {6: 5}):
        agy_enrich._send(work, "01", tmp_path / "책.pdf", [6], {6: "글"}, ask, "flash", at)
    assert drawn == [6, 5] and len(asked) == 2


def test_failed_book_is_not_reported_as_success(tmp_path, monkeypatch):
    """책이 통째로 실패하면 종료 코드로 알린다 — 불합격 쪽이 0이라 성공(0)으로 끝났다(2026-12-25)."""
    monkeypatch.setattr(agy_enrich, "ROOT", tmp_path)
    monkeypatch.setattr(agy_enrich, "set_cache", lambda mds: None)

    def boom(*a, **k):
        raise RuntimeError("앱이 꺼져 있음")
    monkeypatch.setattr(agy_enrich, "run_book", boom)
    assert agy_enrich.main([str(tmp_path / "책.md"), "--retries", "1"]) == 2
