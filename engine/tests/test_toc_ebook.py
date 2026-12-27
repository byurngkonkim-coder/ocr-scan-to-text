"""쪽번호 없는 전자책 차례 R-20 — 실제 판독 원문에서 따온 예(행복잠언3000·학당당한인문학·그렇게일하면)."""
from core import toc_ebook as te, toc_headings as th

NL = chr(10)
BODY = "가".join(["본문 문장이 길게 이어진다. 오늘도 사람들은 서로의 이야기를 들으며 하루를 보냈고 저녁에는 집으로 돌아갔다."] * 2)


def _page(*lines):
    return NL.join(lines)


SERIAL = ["열정을품으라", "봄의 시작", "사랑의귀한존재", "새마음으로", "감사하는생활", "석송령 생각", "1,000분의1인치",
          "말이 씨가 된다", "에디슨의 말", "비닐 공해", "연약한 생명", "3세의 꿈"]


def _serial_book(body_titles=None):
    toc = _page("저자소개", "차례", *[f"{i:03d}{t}" for i, t in enumerate(SERIAL, 1)])
    body = [_page(t, BODY) for t in (body_titles or SERIAL)]
    return ["표지", toc] + body


def test_serial_one_line_one_entry_same_label_form():
    entries, idx = te.extract_serial(_serial_book())
    assert idx == [1]
    assert [e["title"] for e in entries][:4] == ["저자소개", "001 열정을품으라", "002 봄의 시작", "003 사랑의귀한존재"]
    # 번호 바로 뒤가 숫자인 제목 — 번호는 앞 번호+1 인 세 글자만
    assert "007 1,000분의1인치" in [e["title"] for e in entries]
    assert "012 3세의 꿈" in [e["title"] for e in entries]


def test_serial_marks_first_line_and_takes_body_spacing():
    titles = ["열정을 품으라"] + SERIAL[1:]
    pages = _serial_book(titles)
    entries, idx = te.extract_serial(pages)
    stats = {}
    out = te.mark_serial(pages, entries, idx, stats)
    assert "# 001 열정을 품으라" in out[2] and BODY in out[2]
    assert out[1] == "" and stats["found"] == 12


def test_serial_misread_title_between_found_neighbours():
    titles = SERIAL[:4] + ["갑시히는셍휠"] + SERIAL[5:]
    pages = _serial_book(titles)
    entries, idx = te.extract_serial(pages)
    out = te.mark_serial(pages, entries, idx, {})
    assert "# 005 " in out[6]


def test_serial_not_taken_from_body_or_page_numbered_toc():
    assert te.extract_serial(["표지", _page("001 첫째 이야기", BODY, BODY, BODY)] * 3) == ([], [])
    toc = _page("차례", *[f"{i:03d} 제목이다 {i * 7}" for i in range(1, 15)])
    assert te.extract_serial([toc]) == ([], [])


TITLED = _page("CONTENTS", "PROLOGUE|시작하며", "PART 1.", "왜나를 몰라줄까", "▶이렇게 열심히 하는데 왜 몰라주지?",
               "묵묵히는 묻힌다", "PART 2.", "우리 회사는 왜 이럴까?", "왜 못된 상사가 잘나갈까?")


def test_titled_joins_bare_part_label_and_levels():
    entries, idx = te.extract_titled(["표지", TITLED, _page("PART 1", "왜 나를 몰라줄까"), BODY])
    assert idx == [1]                                  # 본문 장 여는 쪽에서 멈춘다
    assert [(e["level"], e["title"]) for e in entries] == [
        (1, "PROLOGUE|시작하며"), (1, "PART 1 왜나를 몰라줄까"), (2, "이렇게 열심히 하는데 왜 몰라주지?"),
        (2, "묵묵히는 묻힌다"), (1, "PART 2 우리 회사는 왜 이럴까?"), (2, "왜 못된 상사가 잘나갈까?")]


def test_titled_needs_toc_line_and_keeps_table_page_out():
    assert te.extract_titled([TITLED.replace("CONTENTS", "오늘의 할 일")]) == ([], [])
    _, idx = te.extract_titled([TITLED, _page("⟨TABLE:6-101⟩", "짧은 줄", "또 짧은 줄", "셋째 줄")])
    assert idx == [0]


def test_body_spacing_changes_only_spaces():
    entries = [{"level": 1, "title": "1장그들은왜실패했나", "page": None}, {"level": 1, "title": "사랑의조건", "page": None}]
    te.body_spacing(entries, ["차례", _page("그들은 왜 실패했나", BODY), _page("사랑의 조건들", BODY)], [0])
    assert [e["title"] for e in entries] == ["1장 그들은 왜 실패했나", "사랑의조건"]


def test_page_numbered_toc_still_read_by_old_parser():
    import ocr_gradio
    toc = _page("차례", *[f"{i}장 제목 {w} {i * 20}" for i, w in enumerate(["바다", "하늘", "나무", "구름", "바람", "햇살"], 1)])
    pages = [toc] + [_page(f"{i}장 제목 {w}", BODY) for i, w in enumerate(["바다", "하늘", "나무", "구름", "바람", "햇살"], 1)]
    old, _ = th.extract_toc_text(pages)
    entries, _, _, stats = ocr_gradio._read_toc(pages, pages)
    assert old and [e["title"] for e in entries] == [e["title"] for e in old] and entries[0]["page"] == 20


def test_unmatched_titled_toc_falls_back():
    import ocr_gradio
    pages = [TITLED] + [BODY] * 5
    assert ocr_gradio._read_toc(pages, pages)[0] == []


def test_tidy_titles_only_adds_space_after_label():
    want = {"1.나는 당신과": "1. 나는 당신과", "1장그들은": "1장 그들은", "chapter 1인문정신": "chapter 1 인문정신",
            "머리말설득은": "머리말 설득은",
            # 그대로 둬야 하는 예
            "3장의 사진": "3장의 사진", "3.1운동": "3.1운동", "1.5배의 힘": "1.5배의 힘", "머리말을 쓰며": "머리말을 쓰며"}
    entries = [{"title": t} for t in want]
    te.tidy_titles(entries)
    assert [e["title"] for e in entries] == list(want.values())


def test_rematch_treats_respaced_heading_as_same():
    from core import text_cleaner
    entries = [{"level": 1, "title": "진정한 사과의5가지 비결", "page": None}]
    stats = {}
    out = text_cleaner.rematch_headings("# 진정한 사과의 5가지 비결" + NL + NL + BODY, entries, stats, respace=False)
    assert stats["missing"] == [] and out.startswith("# 진정한 사과의5가지 비결" + NL)


def test_serial_never_drops_unmatched_body_line_or_other_number():
    """빈틈으로 세운 제목 — 첫 줄 글자가 다르면 본문일 수 있으니 남긴다. 번호 줄도 그 항목 번호일 때만 뗀다."""
    titles = SERIAL[:4] + ["오늘 하루만 견뎌 보자."] + SERIAL[5:]
    pages = _serial_book(titles)
    pages[3] = "2024" [:3] + NL + pages[3]
    entries, idx = te.extract_serial(pages)
    out = te.mark_serial(pages, entries, idx, {})
    assert "# 005 " in out[6] and "오늘 하루만 견뎌 보자." in out[6]
    assert out[3].startswith("202")


def test_serial_front_title_only_near_toc():
    pages = _serial_book() + [BODY] * 10 + [_page("저자소개", BODY)]
    entries, idx = te.extract_serial(pages)
    stats = {}
    out = te.mark_serial(pages, entries, idx, stats)
    assert out[-1] == pages[-1] and stats["found"] == 12


def test_titled_does_not_swallow_dedication_page():
    toc = _page(TITLED, "3. 끝")
    _, idx = te.extract_titled([toc, _page("이 책을", "사랑하는 가족과", "모든 독자에게", "바칩니다"), BODY])
    assert idx == [0]


def test_titled_chapters_restart_under_each_part():
    p1 = _page("차례", "PART 1", "나를 알기", "1장 시작", "2장 걸음", "3장 멈춤", "쉬는 시간")
    p2 = _page("PART 2", "너를 알기", "1장 만남", "2장 대화", "3장 이별", "남은 이야기")
    entries, idx = te.extract_titled([p1, p2, BODY])
    assert idx == [0, 1]
    assert [e["level"] for e in entries] == [1, 2, 2, 2, 3, 1, 2, 2, 2, 3]


def test_counting_words_and_partner_are_not_labels():
    assert te._kind("Partner십 구축") is None and te._kind("10장짜리 보고서") is None and te._kind("3장씩 읽기") is None
    assert te._kind("PART 1 나") == 0 and te._kind("1장그들은왜실패했나") == 1


def test_body_spacing_rejects_broken_words():
    entries = [{"level": 1, "title": "사랑의 귀한존재", "page": None}]
    te.body_spacing(entries, [_page("사 랑의 귀한 존재", BODY)], [])
    assert entries[0]["title"] == "사랑의 귀한존재"


def test_titled_stops_at_part_opening_page():
    toc = _page("차례", "Part 1", "생산력의3대핵심 아이디어", "1.목표를정하라", "2.최종결과물에 집중하라", "3.연연하지마라", "4.떠나라")
    opening = _page("EXTREME", "1", "Dart", "생산력의", "3대핵심아이디어", "Three Big Ideas", "가장 중요한 결과물에 써라")
    assert te.extract_titled([toc, opening, BODY])[1] == [0]


def test_good_enough_threshold():
    assert te.good_enough({"found": 41}, [{}] * 105) and not te.good_enough({"found": 59}, [{}] * 189)
    assert not te.good_enough({"found": 2}, [{}] * 5)


def test_serial_headings_survive_numbered_book_rule(monkeypatch):
    """제목이 '# 001 …' 로 이어져도 명언집 단락 규칙이 '#' 와 번호를 가르지 않는다."""
    from core import text_cleaner
    pages = [f"# {i:03d} 제목 {w}" + NL + NL + "오늘도 사람들은 서로의 이야기를 들으며 하루를 보냈습니다." + w
             for i, w in enumerate("가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허고노도로모보소오조초코토", 1)]
    entries = [{"level": 1, "title": p.split(NL)[0][2:], "page": None} for p in pages]
    text = (NL * 2).join(pages)
    assert text_cleaner.noise_rules.is_numbered_book(text.replace("# ", ""))      # 숨기지 않으면 걸리는 꼴
    out = "".join(text_cleaner._show_headings(*text_cleaner._hide_headings([text])))
    assert out == text
    gen = text_cleaner.iter_clean(pages, toc={"entries": entries, "stats": {"found": len(pages)}}, local=True)
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        cleaned = stop.value
    assert NL + "#" + NL not in NL + cleaned and "# 007 제목 사" in cleaned


def test_titled_does_not_swallow_notes_page():
    notes = _page("편집자 일러두기", "1|인물의 직함과 존칭은 생략했다. 경우에 따라 현대 인물 가운데 이름과 직함이 함께 불리는 게 일반화된",
                  "인물은 직함을 붙였다.", "2|저자가 자주 쓰는 비표준어와 비속어는 인터뷰의 현장감을 살리기 위해 한글맞춤법에 따라 바로잡지 않았다.",
                  "3ㅣ이 책의 제목과 본문에 나오는 말의 표준어는 따로 있으나 저자의 철학적 맥락과 입말의 맛을 살리기 위해 그대로 표기했다.",
                  "4|시와 산문의 띄어쓰기와 맞춤법은 원문을 기준으로 했다. 다른 판본과 다를 수 있음을 미리 밝혀 둔다.")
    assert te.extract_titled([TITLED, notes, BODY])[1] == [0]
