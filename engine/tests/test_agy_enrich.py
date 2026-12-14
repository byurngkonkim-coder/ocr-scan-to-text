"""Antigravity 책별·분할 보강(tools/agy_enrich.py, 2026-12-13) — 가짜 Antigravity 로 시험.
지켜야 할 것: 받은 글은 쪽 번호로 나눠 그 쪽에만 끼운다, 불합격 쪽은 한 쪽씩 한 번 더, 답 파일이 있으면 다시 보내지 않는다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import test_figure_enrich as T
from tools import agy_enrich


def test_bundles_split_one_book_by_size():
    assert agy_enrich.bundles([3, 5, 8, 9, 12], 2) == [[3, 5], [8, 9], [12]]
    assert agy_enrich.bundles([], 10) == []


def test_split_answer_by_page_id():
    text = "=== p6 ===\n```markdown\n여섯째 쪽\n```\n=== p7 ===\n일곱째 쪽\n=== p99 ===\n묶음에 없는 쪽\n\n[conversation: abc]"
    assert agy_enrich.split_answer(text, [6, 7]) == {6: "여섯째 쪽", 7: "일곱째 쪽"}


def _tool_env(tmp_path, monkeypatch, answers):
    md, _ = T._env(tmp_path, monkeypatch, [])
    monkeypatch.setattr(agy_enrich, "_save_images", lambda src, nos, work, name: {n: work / f"{name}_p{n}.png" for n in nos})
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
    assert asked == [] and row["합격"] == 1 and T._TABLE in md.read_text(encoding="utf-8")


def test_long_prompt_is_split_in_half(tmp_path, monkeypatch):
    """질문이 Windows 명령줄 한계를 넘으면 WinError 206 — 묶음을 반으로 나눠 보낸다(2026-12-14 17건)."""
    monkeypatch.setattr(agy_enrich, "MAX_PROMPT", 20)
    monkeypatch.setattr(agy_enrich, "_save_images", lambda src, nos, work, name: {n: n for n in nos})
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
    monkeypatch.setattr(agy_enrich.time, "sleep", lambda s: None)
    monkeypatch.setattr(agy_enrich, "CONV_PAGES", 60)
    agy_enrich._CONV.update(id=None, pages=0)
    q = tmp_path / "q.md"
    q.write_text("".join(f"--- 쪽 ID: p{n} ---\n" for n in range(30)), encoding="utf-8")
    for _ in range(3):
        agy_enrich.ask_agy(q, "flash")
    assert calls == ["new-conversation", "send-message", "new-conversation"]
