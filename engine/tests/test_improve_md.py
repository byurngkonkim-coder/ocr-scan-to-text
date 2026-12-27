"""tools/improve_md — 옛 MD 를 덮어쓰지 않고, 나빠진 책을 가려내고, 멈춘 곳부터 잇는다."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import improve_md as im  # noqa: E402

NL = chr(10)


def test_measure_skips_info_and_page_marks():
    got = im.measure(NL.join(["> 문서 정보", "# 차례", "[p.3]", "## 첫 장", "본문() 이다", "| 표 | 칸 |"]))
    assert got == {"heads": 1, "empty": 1, "chars": 8}


def test_verdict_names_what_got_worse_and_keeps_good_book():
    old = {"heads": 40, "empty": 2, "chars": 1000}
    assert im.verdict(old, {"heads": 45, "empty": 0, "chars": 990}, {"ok": True}) == ""
    bad = im.verdict(old, {"heads": 30, "empty": 3, "chars": 900}, {"ok": False})
    assert all(w in bad for w in ("제목 줄어듦", "빈 괄호", "본문 3%", "순서"))


def test_refuses_to_write_over_old_folder(tmp_path):
    names = tmp_path / "목록.txt"
    names.write_text("책", encoding="utf-8")
    with pytest.raises(SystemExit):
        im.main(names, tmp_path, tmp_path)


def test_log_has_bom_and_failed_book_is_retried(tmp_path, monkeypatch):
    src, new = tmp_path / "옛", tmp_path / "새"
    src.mkdir()
    names = tmp_path / "목록.txt"
    names.write_text(NL.join(["가", "나"]), encoding="utf-8")

    class Now:                                  # 프로세스 대신 그 자리에서
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def submit(self, fn, *a):
            from concurrent.futures import Future
            f = Future()
            try:
                f.set_result(fn(*a))
            except Exception as e:  # noqa: BLE001
                f.set_exception(e)
            return f

    def fake(stem, *_):
        if stem == "나":
            raise ValueError("깨진 원문")
        return [stem, "합격", ""] + [1] * 8

    monkeypatch.setattr(im, "ProcessPoolExecutor", Now)
    monkeypatch.setattr(im, "one", fake)
    im.main(names, src, new)
    assert (new / im.LOG).read_bytes().startswith(b"\xef\xbb\xbf")
    assert im.done_in(new) == {"가"}


def test_lost_sentence_end_is_found_but_respelled_text_is_not():
    BR = NL * 2
    old = "불안감 등이 성과를 크게 훼손하기 때문이다." + BR + "이너게임의 목표는 잠재역량을 발휘하는 것이다."
    cut = "불안감 등이 성과를 크게 훼손하기 때문" + BR + "### 다른 제목" + BR + "이너게임의 목표는 잠재역량을 발휘하는 것이다."
    assert len(im.lost_ends(old, cut)) == 1 and im.lost_ends(old, old.replace(" ", "")) == []
