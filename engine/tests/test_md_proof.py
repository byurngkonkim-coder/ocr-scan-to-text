"""띄어쓰기·오독 교정(tools/md_proof.py) — 뒤죽박죽 경영상식(2026-12-27)에서 나온 함정. 고칠 것과 그대로 둘 것을 함께 시험한다."""
import sys
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE / "tools"))
import md_batch as mb  # noqa: E402
import md_proof as mp  # noqa: E402

NL = chr(10)
AROUND = ("회의실에 모인 사람들은 새로운 제품을 어떻게 팔지 오래 이야기했다.", "아무도 먼저 자리에서 일어나려고 하지 않았다.")


def run(line, *reads, md=None, letters=True):
    """문단 한 줄과 판독들(폭마다 하나) → (고친 줄, 보고)."""
    pages = {"5": {str(w): [AROUND[0], *r.split(NL), AROUND[1]] for w, r in zip(mp.WIDTHS, reads)}}
    md = md or NL.join(["> 문서 정보", "", "[p.5]", line, ""])
    new, rep = mp.proof(md, pages, letters)
    return new.split("[p.5]" + NL)[1].split(NL)[0], rep


# ── 띄어쓰기 ─────────────────────────────────────────────────────────────────

GOOD = "고객이 무엇을 원하는지 먼저 물어보는 회사가 결국 시장에서 살아남는다."


def test_spacing_follows_the_majority_of_readings():
    joined = "고객이 무엇을원하는지 먼저 물어보는 회사가 결국 시장 에서 살아남는다."
    assert run(joined, GOOD, GOOD, joined)[0] == GOOD
    assert run(joined, GOOD, joined, joined)[0] == joined


def test_reading_that_drops_plain_spaces_is_not_followed():
    """문자 인식은 자간이 좁은 글의 빈칸을 세 벌 모두 빠뜨린다('허름한 셋방'→'허름한셋방') — 글자가 든 책에서 2,000곳을 붙였다."""
    line = "그는 허름한 셋방에서 살며 many people 앞에 서는 꿈을 꾸었다."
    read = line.replace("허름한 셋방", "허름한셋방").replace("many people", "manypeople")
    assert run(line, read, read, read)[0] == line


def test_text_inside_pdf_decides_spacing_as_printed():
    pages = mp.layer_pages({5: NL.join(["제 창 세 기 공부", "그는 허름한 셋방에서 우리나라 책을 읽었다."]), 6: "빈칸이없는쪽은믿을수없다"})
    assert list(pages) == ["5"]
    md = NL.join(["[p.5]", "그는 허름한셋방에서 우리 나라 책을 읽었다.", ""])
    assert mp.proof(md, pages, False, True)[0] == NL.join(["[p.5]", "그는 허름한 셋방에서 우리나라 책을 읽었다.", ""])
    assert not any("창 세" in x for x in pages["5"][str(mp.WIDTHS[0])])


def test_line_end_of_reading_says_nothing_about_spacing():
    broken = GOOD.replace("물어보는 회사가", "물어보는" + NL + "회사가").replace("시장에서", "시장" + NL + "에서")
    assert run(GOOD, broken, broken, broken)[0] == GOOD


def test_numbers_and_blanks_keep_their_spacing():
    line = "직원 30명이 1998 2004 두 해에 걸쳐 ( ) 안에 들어갈 말을 찾아 적었다."
    read = "직원 30 명이 19982004 두 해에 걸쳐 () 안에 들어갈 말을 찾아 적었다."
    assert run(line, read, read, read)[0] == line
    empty = line.replace("( )", "()")
    assert run(empty, line, line, line)[0] == empty


# ── 문장부호 ─────────────────────────────────────────────────────────────────

def test_missing_marks_are_added_but_never_replaced():
    line = "그는 고개를 끄덕였다 그러나 사장은 아무 말도 하지 않았다"
    read = "그는 고개를 끄덕였다. 그러나 사장은 아무 말도 하지 않았다."
    got, rep = run(line, read, read, read)
    assert got == read and [d["종류"] for d in rep["done"]] == ["부호", "부호"]
    other = read.replace("끄덕였다.", "끄덕였다,")
    assert run(read, other, other, other)[0] == read


def test_doubtful_mark_goes_to_review():
    line = "그는 고개를 끄덕였다 그러나 사장은 아무 말도 하지 않았다."
    read = line.replace("끄덕였다", "끄덕였다,")
    got, rep = run(line, read, read, read)
    assert got == line and rep["review"][0]["종류"] == "부호"
    read = line.replace("그러나 사장은", "그러나! 사장은")                         # 바른 글에도 '!' 를 끼워 읽는다(세이노 2곳)
    assert run(line, read, read, read)[0] == line


@pytest.mark.parametrize("line, dot", [
    ("오래된 건물은 유지보수에 드는 비용이 해마다 늘어나게 마련이다.", ("유지보수", "유지·보수")),
    ("이 문제를 두고 경제학자들은 주인 대리인 문제라고 부른다고 한다.", ("주인 대리인", "주인·대리인")),
])
def test_middle_dot_between_nouns_is_added(line, dot):
    read = line.replace(*dot)
    assert run(line, read, read, read)[0] == read


@pytest.mark.parametrize("line, dot", [
    ("공정거래법의 정식 이름은 독점규제 및 공정거래에 관한 법률이다.", ("이름은 독점", "이름은 ·독점")),
    ("제품에 맞는 표적시장을 고르는 일을 타깃팅이라고 부른다고 한다.", ("시장을", "시장·을")),
    ("그런 현상을 두고 사람들은 편승효과라고도 하고 유행이라고도 한다.", ("효과라고도", "효과·라고도")),
    ("그것은 책임까지 스스로 지는 가장 강력한 사업부 제도라고 한다.", ("강력한", "강력·한")),
])
def test_quote_misread_as_middle_dot_is_not_added(line, dot):
    """문자 인식은 작은따옴표를 '·' 로 읽는다 — 뒤죽박죽에서 넣은 가운뎃점 55곳의 반 넘게가 그랬다."""
    read = line.replace(*dot)
    got, rep = run(line, read, read, read)
    assert got == line and not rep["review"]


# ── 글자 ─────────────────────────────────────────────────────────────────────

def test_misread_letter_is_fixed_when_readings_agree_and_sentence_improves():
    line = GOOD.replace("먼저", "먼지")
    got, rep = run(line, GOOD, GOOD, line)
    assert got == GOOD and rep["done"][0]["지금"] == "먼지" and rep["done"][0]["판독"] == "먼저"
    assert run(line, GOOD, line, line)[0] == line


def test_worse_sentence_is_noise_and_numbers_and_foreign_letters_go_to_review():
    worse = GOOD.replace("회사가", "희사가")
    got, rep = run(GOOD, worse, worse, worse)
    assert got == GOOD and not rep["review"]                                       # 검토 목록이 잡음으로 차지 않게
    line = "이 회사는 1998년 가을에 1BM 출신 직원들과 함께 문을 열었다."
    read = line.replace("1998", "1993").replace("1BM", "IBM")
    got, rep = run(line, read, read, read)
    assert got == line and not rep["done"] and len(rep["review"]) == 2


def test_word_repeated_in_book_is_not_changed_even_if_all_readings_agree():
    """'퍼스트 무버' 를 세 벌이 똑같이 '무비' 로 읽었다. 거꾸로 되풀이된 오독일 수도 있어 사람이 정한다."""
    line = "시장에 가장 먼저 들어간 회사를 퍼스트 무버라고 부르는 사람이 많다."
    read = line.replace("무버", "무비")
    md = NL.join(["[p.3]", *["퍼스트 무버는 시장을 연다."] * 5, "", "[p.5]", line, ""])
    got, rep = run(line, read, read, read, md=md)
    assert got == line and rep["review"][0]["판독"].startswith("무비")
    assert mp.grouped([{**rep["review"][0], "쪽": n} for n in (9, 5, 5)])[0]["쪽"] == "5 9"


def test_misreading_repeated_in_book_is_fixed_only_when_it_is_plain():
    """'저럼한' 처럼 되풀이된 오독은 고치고, 책이 고른 표기('엘론'·'유니버셜')는 그대로 둔다."""
    line = "이 가게는 좋은 물건을 저럼한 가격에 파는 곳으로 널리 알려져 있다."
    read = line.replace("저럼한", "저렴한")
    md = NL.join(["[p.3]", *["저럼한 물건이 많다."] * 5, "", "[p.5]", line, ""])
    assert run(line, read, read, read, md=md)[0] == read
    assert run(line, read, read, line, md=md)[0] == line                           # 되풀이된 말은 세 벌이 모두 같아야 한다
    for old, new in (("엘론", "일론"), ("유니버셜", "유니버설")):
        line = f"그 사람은 {old} 이야기를 꺼낼 때마다 목소리가 커지곤 했다고 한다."
        read = line.replace(old, new)
        md = NL.join(["[p.3]", *[f"{old} 이야기가 많다."] * 5, "", "[p.5]", line, ""])
        assert run(line, read, read, read, md=md)[0] == line, old


def test_habit_of_dropping_strokes_is_not_trusted():
    """'칩'→'집', '키'→'기' 는 문자 인식의 버릇이다. 획이 늘어나는 쪽(동→통)은 믿는다."""
    assert mp._drops_stroke("칩", "집") and mp._drops_stroke("야", "아") and mp._drops_stroke("버", "비")
    assert not any(mp._drops_stroke(a, b) for a, b in (("동", "통"), ("벽", "박"), ("집", "칩"), ("", "겐"), ("빛", "빚")))
    line = "인텔은 새로운 칩을 개발한 뒤에 컴퓨터 시장을 크게 바꾸어 놓았다."
    read = line.replace("칩을", "집을")
    got, rep = run(line, read, read, read)
    assert got == line


def test_letters_are_never_dropped_automatically():
    line = "이 회사는 앞으로도 개발자 지원 도구구가 가장 중요하다고 말했다."
    read = line.replace("도구구가", "도구가")
    got, rep = run(line, read, read, read)
    assert "도구구가" in got and rep["review"][0]["까닭"] == "글자가 줄어듦"


def test_two_letters_change_together_only_when_all_three_agree():
    """'꾸짓었습니다' 를 두 벌이 '꾸짖있습니다' 로 읽어 다른 오자로 바꿨다(이익이 없으면 회사가 아니다)."""
    line = "일하려는 직원을 보면 늘 이렇게 꾸짓었습니다. 모든 직원을 위한다는 목적이었다."
    read = line.replace("꾸짓었", "꾸짖있")
    assert run(line, read, read, line)[0] == line


def test_original_letters_of_digital_pdf_are_not_changed():
    line = GOOD.replace("먼저", "먼지")
    got, rep = run(line, GOOD, GOOD, GOOD, letters=False)
    assert got == line and rep["review"][0]["판독"] == "먼저"


# ── 건드리지 않는 줄·쪽 ──────────────────────────────────────────────────────

@pytest.mark.parametrize("head", ["## ", "| ", "> ", "[그림] ", "(그림) ", "<!-- 표 -->"])
def test_titles_tables_and_quotes_are_left_alone(head):
    line = head + GOOD.replace("무엇을 원하는지", "무엇을원하는지")
    assert run(line, GOOD, GOOD, GOOD)[0] == line


def test_paragraph_running_over_the_page_and_unmarked_page_are_read():
    a, b = GOOD[:20], GOOD[20:].strip()
    joined = GOOD.replace(" ", "")
    pages = {"5": {str(w): [AROUND[0], a] for w in mp.WIDTHS}, "6": {str(w): [b, AROUND[1]] for w in mp.WIDTHS}}
    assert GOOD.replace(" ", "")[:30] in mp.proof("[p.5]" + NL + joined + NL + "[p.7]" + NL, pages)[0].replace(" ", "")
    assert mp.proof("[p.5]" + NL + joined + NL + "[p.7]" + NL, pages)[1]["spaces"] >= 6
    far = mp.proof("[p.9]" + NL + joined + NL, pages)
    assert far[1]["spaces"] == 0 and far[1]["unread"] == [9]


# ── 교정 앞뒤 견주기 ─────────────────────────────────────────────────────────

def test_damage_names_everything_that_must_not_change():
    old = NL.join(["# 1장", "", "[p.1]", "| 가 | 나 |", "> 인용", "3명이 ( ) 안에 적었다."])
    none = {"done": []}
    assert mp.damage(old, old.replace("적었다", "적 었다"), none) == []
    for a, b, word in (("# 1장", "# 1 장", "제목"), ("[p.1]", "[p.2]", "쪽 표지"), ("| 가 |", "| 각 |", "표"), ("> 인용", "> 인 용", "인용"),
                       ("( )", "()", "빈칸"), ("3명", "8명", "숫자"), ("적었다", "적었", "한글 수")):
        assert any(word in w for w in mp.damage(old, old.replace(a, b), none)), word
    assert mp.damage(old, old.replace("적었다", "적었"), {"done": [{"빠질 글자": "다", "넣을 글자": ""}]}) == ["교정 뒤 한글 수가 1% 넘게 달라짐(-1자)"]


# ── 문자 인식 돌리기 ─────────────────────────────────────────────────────────

@pytest.fixture
def pdf(tmp_path):
    import pymupdf
    d = pymupdf.open()
    for n in range(3):
        d.new_page().insert_text((50, 80), f"회사 이야기 {n + 1}", fontname="korea", fontsize=20)
    d.save(tmp_path / "책.pdf")
    return tmp_path / "책.pdf"


def test_page_lost_midway_is_read_again_and_stop_resumes(tmp_path, pdf, monkeypatch):
    """그림 만들기·문자 인식이 도중에 끊기면 그 뒤 쪽이 조용히 빠졌다."""
    calls = []

    def fake(*args, timeout):
        for p in sorted(Path(args[1]).glob("*.png")):
            calls.append(p.stem)
            if p.stem != "2_2400" or calls.count(p.stem) > 1:
                p.with_suffix(".txt").write_text(p.stem, encoding="utf-8")
        return ""
    monkeypatch.setattr(mp, "_run_ps", fake)
    saved = tmp_path / "저장" / "책.json"
    got = mp.read_pages(pdf, saved, tmp_path / "_멈춤")
    assert calls.count("2_2400") == 2 and len(calls) == 4 and all(list(got[str(n)]) == ["2400"] for n in (1, 2, 3))
    calls.clear()
    assert mp.read_pages(pdf, saved, tmp_path / "_멈춤") == got and not calls         # 저장한 것을 다시 읽지 않는다
    (tmp_path / "_멈춤").touch()
    assert mp.read_pages(pdf, tmp_path / "새.json", tmp_path / "_멈춤") is None


def test_page_that_never_reads_is_left_out(tmp_path, pdf, monkeypatch):
    monkeypatch.setattr(mp, "_run_ps", lambda *a, timeout: "")
    assert mp.read_pages(pdf, tmp_path / "책.json", tmp_path / "_멈춤") == {}


def test_book_is_improved_without_correction_on_pc_without_korean_ocr(tmp_path, pdf, monkeypatch):
    monkeypatch.setattr(mp, "available", lambda: False)
    md, row, why = mb.correct(tmp_path, "책.md", pdf, "[p.1]" + NL + GOOD)
    assert md.endswith(GOOD) and "건너뜀" in row["교정"] and why == [] and not (tmp_path / mb.FIXES).exists()


def test_lists_come_back_with_the_book(tmp_path, pdf, monkeypatch):
    monkeypatch.setattr(mp, "available", lambda: True)
    monkeypatch.setattr(mp, "born_digital", lambda p: False)
    monkeypatch.setattr(mp, "read_pages", lambda *a: {"1": {str(w): [GOOD] for w in mp.WIDTHS}})
    line = GOOD.replace("먼저", "먼지").replace("무엇을 원", "무엇을원")
    md, row, why = mb.correct(tmp_path, "하위/책.md", pdf, "[p.1]" + NL + line)
    assert md.endswith(GOOD) and why == [] and (row["고친 띄어쓰기"], row["고친 글자"], row["교정"]) == (1, 1, "함")
    assert [d["판독"] for d in row[mb.FIXES]] == ["먼저"] and row[mb.REVIEWS] == []
    assert not (tmp_path / mb.FIXES).exists()                                          # 여러 책을 함께 돌리므로 파일은 부른 쪽이 쓴다
    monkeypatch.setattr(mp, "read_pages", lambda *a: None)
    assert mb.correct(tmp_path, "책.md", pdf, md)[0] is None                           # 멈춤


def test_digital_pdf_is_told_from_scan_with_hidden_text(tmp_path, pdf):
    import pymupdf
    d = pymupdf.open()
    d.new_page().insert_text((50, 80), "hidden words", render_mode=3)
    d.save(tmp_path / "스캔.pdf")
    assert mp.born_digital(pdf) and not mp.born_digital(tmp_path / "스캔.pdf")


def test_ocr_script_is_crlf_ascii():
    raw = mp.OCR_PS1.read_bytes()
    assert max(raw) < 128 and raw.count(b"\n") == raw.count(b"\r\n") > 10


def test_windows_ocr_really_reads_korean(tmp_path, pdf):
    if not mp.available():
        pytest.skip("이 PC 에 윈도우 한국어 문자 인식이 없음")
    got = mp.read_pages(pdf, tmp_path / "책.json", tmp_path / "_멈춤")
    assert all("회사" in "".join(got[str(n)][str(w)]) for n in (1, 2, 3) for w in mp.READ_AT)


# ── 한 번만 더 읽기(2026-12-27) — 처음 판독이 이미 한 벌이라, 한 벌 더 읽어 Kiwi 와 함께 견주면 충분하다 ──

def test_one_reading_is_enough_for_spacing_and_period():
    joined = GOOD.replace("무엇을 원하는지", "무엇을원하는지").rstrip(".")
    assert run(joined, GOOD)[0] == GOOD
    assert mp.READ_AT == (2400,) and set(mp.READ_AT) <= set(mp.WIDTHS)


def test_one_reading_does_not_undo_good_text():
    assert run(GOOD, GOOD.replace("원하는지 먼저", "원하는지먼저").replace("고객이", "고객미"))[0] == GOOD


def test_moved_tables_and_diagrams_are_not_touched():
    """옛 MD 에서 옮겨 온 표(HTML)·도식(mermaid)은 줄 앞 빈칸까지 그대로 — 달라지면 책이 통째로 불합격한다."""
    glued = "고객이 무엇을원하는지 먼저 물어보는 회사가"
    table = NL.join(["<table>", "  <tr>", f"    <td>{glued}</td>", "  </tr>", "</table>"])
    chart = NL.join(["```mermaid", "flowchart TD", f'  A["{glued}"] --> B', f"  {glued}", "```"])
    md = NL.join(["> 문서 정보", "", "[p.5]", table, "", chart, "", glued + " 결국 시장에서 살아남는다.", ""])
    pages = {"5": {"2400": [AROUND[0], GOOD, AROUND[1]]}}
    new, rep = mp.proof(md, pages)
    assert table in new and chart in new and GOOD in new and not mp.damage(md, new, rep)
