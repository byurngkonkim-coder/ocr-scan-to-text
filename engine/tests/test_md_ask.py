"""AI 교정(tools/md_ask.py · md_batch.ai_correct) — 의심 낱말만 여러 책을 섞어 묻고, 판독이 읽은 글자로만 바꾼다. 실제로 묻지 않는다."""
import os
import re
import sys
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE / "tools"))
import md_ask as ma  # noqa: E402
import md_batch as mb  # noqa: E402
import md_check as mc  # noqa: E402
import md_proof as mp  # noqa: E402
import md_swap  # noqa: E402

NL = chr(10)
LINE = "회의실에 모인 사람들은 새로운 제풍을 어떻게 팔지 오래 이야기했다."
READ = LINE.replace("제풍", "제품")


def readings(*reads, n="5"):
    return {n: {str(w): r.split(NL) for w, r in zip(mp.WIDTHS, reads)}}


# ── 의심 낱말 ────────────────────────────────────────────────────────────────

def test_one_reading_is_enough_to_ask_but_same_letters_are_not_asked():
    md = NL.join(["[p.5]", LINE, ""])
    got = mp.suspects(md, readings(READ, LINE, LINE))
    assert [(s["쪽"], s["old"], s["new"]) for s in got] == [(5, "풍", "품")]
    assert mp.suspects(md, readings(LINE, LINE, LINE)) == []


def test_short_word_in_a_figure_is_found_without_a_sentence_around_it():
    md = NL.join(["[p.5]", "공유지의 회극", ""])
    read = "머리글" + NL + "전혀 다른 줄" + NL + "비극"
    assert mp.suspects(md, readings(read, read, read)) == []                        # 두 글자 말은 우연히 맞는 짝이 많다
    md = NL.join(["[p.5]", "안내 스타벽스", ""])
    read = "머리글" + NL + "스타벅스" + NL + "전혀 다른 줄"
    assert [(s["old"], s["new"]) for s in mp.suspects(md, readings(read, read, read))] == [("벽", "벅")]
    assert mp.suspects(md, readings(read, "딴 글", "딴 글")) == []                    # 짧은 말은 두 벌이 같아야 묻는다


@pytest.mark.parametrize("line, read", [
    ("## " + LINE, READ), ("| " + LINE + " |", READ), (LINE.replace("제풍", "3개"), READ), (LINE.replace("제풍", "제풍들"), READ)])
def test_titles_tables_numbers_and_dropped_letters_are_not_asked(line, read):
    assert [s for s in mp.suspects(NL.join(["[p.5]", line, ""]), readings(read, read, read)) if s["old"] != "풍"] == []
    if line[0] in "#|":
        assert mp.suspects(NL.join(["[p.5]", line, ""]), readings(read, read, read)) == []


def test_chosen_letter_is_changed_in_place_and_nothing_else():
    md = NL.join(["> 문서 정보", "", "[p.5]", "  " + LINE, "", "## " + LINE, ""])
    new, done = mp.swap_letters(md, mp.suspects(md, readings(READ, READ, READ)))
    assert new == md.replace("  " + LINE, "  " + READ) and len(done) == 1
    assert done[0]["지금"] == "제풍을" and done[0]["판독"] == "제품을" and mp.damage(md, new, {"done": done}) == []


def test_two_answers_for_one_spot_take_the_one_read_more_often():
    md = NL.join(["[p.5]", LINE, ""])
    s = mp.suspects(md, readings(READ, READ, LINE.replace("제풍", "제푸")))
    assert mp.swap_letters(md, s)[0] == md.replace("풍", "품") and len(mp.swap_letters(md, s)[1]) == 1


# ── 묻기 ─────────────────────────────────────────────────────────────────────

ITEM = {"l": "새로운 제", "old": "풍", "new": "품", "r": "을 어떻게"}


def test_answer_must_be_numbers_that_were_asked():
    assert ma.numbers("[1, 3]", 3) == {0, 2} and ma.numbers("고른 번호입니다" + NL + "[2]", 3) == {1} and ma.numbers("[]", 3) == set()
    for bad in ("", "모르겠습니다", "[4]", "[0]"):
        with pytest.raises(RuntimeError):
            ma.numbers(bad, 3)
    with pytest.raises(RuntimeError):                                              # 다 맞다는 답은 보지 않고 쓴 것
        ma.numbers(str(list(range(1, 101))), 100)


def test_prompt_shows_only_a_few_letters_around_and_fits_the_command_line():
    text = ma.prompt([ITEM] * ma.ASK_SIZE)
    assert "1. …새로운 제{ 풍 | 품 }을 어떻게…" in text
    long = {**ITEM, "l": "가" * mp.AROUND_L, "r": "나" * mp.AROUND_R}
    assert len(ma.prompt([long] * ma.ASK_SIZE)) < 30000


def test_failed_question_is_asked_once_more(monkeypatch):
    said = iter(["모르겠습니다", "[1]"])
    monkeypatch.setattr(ma, "_talk", lambda text: next(said))
    assert ma.ask([ITEM]) == {0}


# ── 여러 책을 한 번에 ────────────────────────────────────────────────────────

@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """합격 두 권·불합격 한 권·PDF 글자 책 한 권."""
    out, src = mb.prepare(tmp_path / "결과"), tmp_path / "책"
    src.mkdir()
    for n, verdict, proofed in (("가.md", "합격", "함"), ("나.md", "합격", "함"), ("다.md", "확인 필요", "함"), ("라.md", "합격", mb.BORN)):
        md = mb.work_md(out, n)
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(NL.join(["[p.5]", LINE, ""]), encoding="utf-8")
        (src / n).write_text("옛 글", encoding="utf-8")
        cache = mb.work_proof(out, n)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(mb.json.dumps({"pdf": ["x", 1], "pages": readings(READ, READ, READ)}), encoding="utf-8")
        mb.append_csv(out / mb.LOG, mb.LOG_COLS, {"시각": "2026-12-27 10:00", "MD": n, "MD 폴더": str(src), "판정": verdict, "교정": proofed,
                                                  "고친 글자": 1, "옛 지문": md_swap.sha(src / n), "새 지문": md_swap.sha(md)})
        mb.put_rows(out / mb.REVIEWS, mb.REVIEW_COLS, (n, str(src)), [
            {"종류": "글자", "지금": "제풍을", "판독": "제품을"}, {"종류": "글자", "지금": "가나다", "판독": "가다"}, {"종류": "숫자", "지금": "1", "판독": "7"},
            {"종류": mb.SUSPECT, "지금": "제풍", "판독": "제품"}, {"종류": mb.SUSPECT, "지금": "회의실", "판독": "화의실"}])
    monkeypatch.setattr(ma, "ready", lambda: "")
    return out


def body(out, n):
    return mb.work_md(out, n).read_text(encoding="utf-8")


def test_books_share_one_question_and_lists_are_one_file_each(shelf, monkeypatch):
    asked = []
    monkeypatch.setattr(ma, "ask", lambda items: asked.append(items) or set(range(len(items))))
    mb.ai_correct(shelf)
    assert [len(x) for x in asked] == [2]                                          # 두 권이 한 질문에
    assert "제품" in body(shelf, "가.md") and "제품" in body(shelf, "나.md")
    assert "제풍" in body(shelf, "다.md") and "제풍" in body(shelf, "라.md")
    fixes = mb.read_csv(shelf / mb.FIXES)
    assert [(r["책"], r["판독"], r["까닭"]) for r in fixes] == [("가.md", "제품을", "AI 가 고름"), ("나.md", "제품을", "AI 가 고름")]
    left = [(r["지금"]) for r in mb.read_csv(shelf / mb.REVIEWS) if r["책"] == "가.md"]
    assert left == ["가나다", "1", "회의실"]                                                  # 물어본 것은 사람이 볼 목록에서 뺀다
    row = next(r for r in mb.ready(shelf) if r["MD"] == "가.md")                     # 바뀐 새 MD 로 교체할 수 있다
    assert row["AI 가 고친 글자"] == "1" and row["사람이 볼 말"] == "3" and len(mb.ready(shelf)) == 3
    mb.ai_correct(shelf)
    assert len(asked) == 1                                                         # 한 책은 다시 묻지 않는다
    assert not [d for d, _, names in os.walk(shelf) if Path(d) != shelf and ("목록" in d or any("목록" in n for n in names))]


def test_wrong_choice_is_left_and_file_is_not_touched(shelf, monkeypatch):
    monkeypatch.setattr(ma, "ask", lambda items: set())
    before = body(shelf, "가.md")
    mb.ai_correct(shelf, 1)
    assert body(shelf, "가.md") == before
    assert [r["MD"] for r in mb.last_rows(shelf).values() if r["AI 교정"]] == ["가.md"]


def test_book_of_a_failed_question_is_kept_for_next_time(shelf, monkeypatch):
    def fail(items):
        raise RuntimeError("한도")
    monkeypatch.setattr(ma, "ask", fail)
    mb.ai_correct(shelf)
    assert "제풍" in body(shelf, "가.md") and not any(r["AI 교정"] for r in mb.last_rows(shelf).values())
    monkeypatch.setattr(ma, "ask", lambda items: set(range(len(items))))
    mb.ai_correct(shelf)
    assert "제품" in body(shelf, "가.md")


def test_book_split_over_questions_waits_for_all_and_two_failures_stop_sending(shelf, monkeypatch):
    monkeypatch.setattr(ma, "ASK_SIZE", 1)
    monkeypatch.setattr(ma, "AT_ONCE", 1)
    two = NL.join(["[p.5]", LINE.replace("사람들", "사람둘"), ""])
    for n in ("가.md", "나.md"):
        md = mb.work_md(shelf, n)
        md.write_text(two, encoding="utf-8")
        row = mb.last_rows(shelf)[f"{shelf.parent / '책'}|{n}"]
        mb.append_csv(shelf / mb.LOG, mb.LOG_COLS, row | {"새 지문": md_swap.sha(md)})
    asked = []

    def fail(items):
        asked.append(items)
        raise RuntimeError("한도")
    monkeypatch.setattr(ma, "ask", fail)
    mb.ai_correct(shelf)
    assert len(asked) == 2 and body(shelf, "가.md") == two                          # 낱말 넷 가운데 둘까지만 묻고 그만둔다
    monkeypatch.setattr(ma, "ask", lambda items: {0})
    mb.ai_correct(shelf)
    assert body(shelf, "가.md") == body(shelf, "나.md") == NL.join(["[p.5]", READ, ""])


def test_book_changed_after_judging_or_while_asking_is_left_alone(shelf, monkeypatch):
    mb.work_md(shelf, "가.md").write_text("사람이 고침", encoding="utf-8")

    def ask(items):
        mb.work_md(shelf, "나.md").write_text("그 사이 고침", encoding="utf-8")
        return set(range(len(items)))
    monkeypatch.setattr(ma, "ask", ask)
    mb.ai_correct(shelf)
    assert body(shelf, "가.md") == "사람이 고침" and body(shelf, "나.md") == "그 사이 고침"


def test_nothing_is_sent_when_app_is_off(shelf, monkeypatch):
    monkeypatch.setattr(ma, "ready", lambda: "앱이 꺼져 있습니다")
    monkeypatch.setattr(ma, "ask", lambda items: pytest.fail("보내면 안 됨"))
    with pytest.raises(SystemExit, match="꺼져"):
        mb.ai_correct(shelf)


def test_improve_never_asks_ai():
    """AI 교정은 사용자가 따로 눌렀을 때만 — '개선' 이 부르는 함수에는 없다."""
    import inspect
    for f in (mb.improve, mb.improve_one, mb.correct, mb.diagnose):
        assert not re.search(r'md_ask|ai_correct|\bma\.', inspect.getsource(f))


# ── 목록 파일 ────────────────────────────────────────────────────────────────

def test_redone_book_replaces_only_its_own_rows(tmp_path):
    p = tmp_path / mb.REVIEWS
    mb.put_rows(p, mb.REVIEW_COLS, ("가.md", "M"), [{"지금": "1"}, {"지금": "2"}])
    mb.put_rows(p, mb.REVIEW_COLS, ("가.md", "다른 폴더"), [{"지금": "3"}])
    mb.put_rows(p, mb.REVIEW_COLS, ("가.md", "M"), [{"지금": "4"}])
    assert [r["지금"] for r in mb.read_csv(p)] == ["3", "4"] and p.read_bytes().startswith(b"\xef\xbb\xbf")


def test_old_log_without_new_columns_is_widened_not_shifted(tmp_path):
    p = tmp_path / "점검표.csv"
    mb.append_csv(p, ["MD", "새 지문"], {"MD": "가", "새 지문": "x"})
    mb.append_csv(p, ["MD", "AI 교정", "새 지문"], {"MD": "나", "AI 교정": "함", "새 지문": "y"})
    assert [(r["MD"], r["AI 교정"], r["새 지문"]) for r in mb.read_csv(p)] == [("가", "", "x"), ("나", "함", "y")]
    assert mc.REMAKE                                                               # 갈래 이름은 그대로
