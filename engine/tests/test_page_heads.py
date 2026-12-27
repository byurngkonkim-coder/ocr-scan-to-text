"""쪽 모양으로 제목 찾기 R-25 — 불안세대 119쪽·공자의논어 200쪽 실측 축약(2026-12-26)."""
import ocr_gradio
from core import page_heads as ph, side_blocks as sb
from core.types import OCREngine, PageResult

NL = chr(10)
BODY = "가나다라마바사아자차카타파하가나다라마바사아자차카타파하가나다라마바사아자차카타파하"


def _cand(rows, h=24):
    """rows: (글, 글자 폭, 왼쪽(None 이면 가운데), 앞 간격)."""
    y, lines, boxes = 100, [], []
    for t, w, x, gap in rows:
        y += gap
        x = 100 + (42 * 16 - w * sb._units(t)) / 2 if x is None else x
        x1 = x + w * sb._units(t)
        high = h * max(1, w / 16) if len(t) > 3 or w < 40 else h      # 큰 글씨는 줄도 높다
        lines.append(t); boxes.append([[x, y], [x1, y], [x1, y + high], [x, y + high]])
        y += high
    return ph.candidates(lines, boxes)


B = [(BODY, 16, 100, 4)] * 4


def _book(titles):
    return [_cand([(t, 17, None, 40), (BODY, 16, 100, 40)] + B) for t in titles]


NAMES = ["과연 군자다운 사람인지", "말 잘하는 사람을", "옛 성현의 훌륭한 발자취", "지나친 것과 미치지 못하는 것", "모두가 형제인데"]


def test_chapter_plate_and_section():
    page = _cand([("10장", 16, None, 0), ("정부와 테크 회사가", 22, None, 24), ("지금 할 수 있는 일", 22, None, 4),
                  (BODY, 16, 100, 90)] + B + [("뇌줄기 바닥을 향한 경주", 20, 100, 60), (BODY, 16, 100, 40)] + B)
    got = ph.outline([page] + _book(NAMES))
    assert got[0] == (0, ["10장", "정부와 테크 회사가", "지금 할 수 있는 일"], 1)
    assert got[1] == (0, ["뇌줄기 바닥을 향한 경주"], 2)


def test_not_titles():
    rows = [("그는 이렇게 말했다.", 20, 100, 60), ("축 이름표", 20, 260, 60), ("*전략이 성공할 경우", 20, 100, 60),
            ("본문과 같은 크기의 짧은 줄", 16, 100, 60), ("1,234", 22, None, 60), (BODY, 16, 100, 60)]
    page = _cand(B + rows + B)
    assert [h for h in ph.outline([page] + _book(NAMES)) if h[0] == 0] == []


def test_running_header_and_few_titles_give_no_outline():
    assert ph.outline(_book(["논어 이야기"] * 9)) == []
    assert ph.outline(_book(NAMES[:3])) == []


def test_title_glued_to_first_sentence_is_split():
    raws = [f"앞 글이다.{NL}{t} 자로가 자고를 비읍의 수장으로 천거하였다." for t in NAMES]
    out, entries = ph.apply(raws, _book(NAMES))
    assert out[1] == f"앞 글이다.{NL}# 말 잘하는 사람을{NL}자로가 자고를 비읍의 수장으로 천거하였다."
    assert [e["title"] for e in entries] == NAMES


def test_toc_name_wins_and_extra_title_goes_below():
    toc = [{"level": 1, "title": "과연 군자다운 사람인가", "page": 3}, {"level": 1, "title": "모두가 형제인데", "page": 9}]
    raws = [t + NL + "본문이다." for t in NAMES[:4]] + ["# 모두가 형제인데" + NL + "본문이다."]
    out, entries = ph.apply(raws, _book(NAMES), toc)
    assert out[0].startswith("# 과연 군자다운 사람인가")
    assert [(e["level"], e["title"]) for e in entries] == [(1, toc[0]["title"]), (2, NAMES[1]), (2, NAMES[2]), (2, NAMES[3]), (1, NAMES[4])]


def test_prepass_builds_toc_from_page_shape():
    pages = [PageResult(page_num=i + 1, raw_text=t + NL + "본문 글이 이어진다.", corrected_text=t + " 본문 글이 이어진다.",
                        engine=OCREngine.RAPIDOCR, confidence=95, heads=h) for i, (t, h) in enumerate(zip(NAMES, _book(NAMES)))]
    texts, toc = ocr_gradio._toc_prepass(pages)
    assert all(t.startswith("# ") for t in texts)
    assert "제목 5개" in toc["note"]


def test_part_above_chapter_and_summary_below():
    def one(t, w):
        return _cand([(t, w, 100, 40), (BODY, 16, 100, 40)] + B)
    pages = [one("더 건강한 아동기를", 80), one("8장 영적 고양", 24), one("영적 수행", 20), one("8장 요점 정리", 20), one("9장 집단행동", 24)]
    assert [lv for _, _, lv in ph.outline(pages)] == [1, 2, 3, 3, 2]


def test_display_quotes_are_not_titles():
    # 철학자,철학을말하다 20~27쪽 — 명언을 크게 띄어 쓴 쪽이 이어진다
    quotes = ["옛날 참다운 사람들은", "발뒤꿈치로 숨을 쉬고", "고문을 받고 있는 사람이", "울부짖을 권리를 갖는 것과"]
    page = _cand([(q, 20, 100, 60) for q in quotes] + [(BODY, 16, 100, 60)] + B[:2])
    assert ph.outline([page] * 2 + _book(NAMES[:4])) == []


def test_lone_short_line_same_size_is_title():
    # 메타인지의힘 75쪽 — 본문만 한 글씨지만 위아래가 크게 비었다
    page = _cand(B * 2 + [("보이지 않는 것을", 16.5, 100, 90), ("보이게 하려는 노력", 16.5, 100, 6), (BODY, 16, 100, 90)] + B)
    assert [h[0] for h in page["heads"]] == [["보이지 않는 것을", "보이게 하려는 노력"]]
    near = _cand(B * 2 + [("보이지 않는 것을", 16.5, 100, 40), (BODY, 16, 100, 40)] + B)
    assert ph.outline([near] + _book(NAMES))[0][0] == 1


def test_classical_verse_is_not_title_but_hanja_name_is():
    rows = [("하면 有社稷焉하니", 30, 100, 60), ("何必讀書然後에 學이리이까? (하필독서 연후 위학)", 20, 100, 60), ("자왈 과유불급", 40, 100, 60)]
    assert _cand(B + rows + B)["heads"] == []
    assert [h[0] for h in _cand([("제12편", 22, None, 0), ("안연顔淵", 30, None, 10), (BODY, 16, 100, 90)] + B)["heads"]] == [["제12편", "안연顔淵"]]


def test_cover_title_and_spoken_line_are_not_titles():
    cover = _cand([("불안세대", 60, None, 300)])
    talk = _cand([("“정말 그럴까?”", 17, None, 60), (BODY, 16, 100, 40)] + B)
    asked = _cand([("행복이란 무엇인가?", 22, 100, 60), (BODY, 16, 100, 40)] + B)
    assert [h[1] for h in ph.outline([cover, talk, asked] + _book(NAMES))][:2] == [["행복이란 무엇인가?"], [NAMES[0]]]


def test_short_toc_name_needs_exact_match():
    toc = [{"level": 1, "title": "서론", "page": 1}, {"level": 1, "title": NAMES[4], "page": 9}]
    raws = ["결론" + NL + "본문이다."] + [t + NL + "본문이다." for t in NAMES]
    _, entries = ph.apply(raws, _book(["결론"] + NAMES), toc)
    assert {"서론", "결론"} <= {e["title"] for e in entries}


def test_wide_but_not_tall_line_is_misread_text():
    # 논어 199쪽 — '이니라' 한 줄이 한자를 놓쳐 폭만 넓다
    assert _cand(B * 2 + [("이니라", 54, 100, 60), (BODY, 16, 100, 60)] + B)["heads"] == []


def test_repeated_line_on_chapter_pages_does_not_drop_the_chapter():
    # 메타인지의힘 66쪽 — 장 표제 쪽마다 'THE POWER OF METACOGNITION' 이 있다
    def chapter(no, name):
        return {"body": None, "total": 60, "heads": [[[f"{no}장"], 42, False], [[name], 40, False],
                                                     [["THE POWER OF", "METACOGNITION"], 88, False]]}
    pages = [p for no, name in enumerate(NAMES, 1) for p in (chapter(no, name), _cand(B * 2))]
    assert [ls[-1] for _, ls, lv in ph.outline(pages) if lv == 1] == NAMES


def test_author_page_scrap_and_colophon_are_not_titles_but_number_keeps_level():
    author = _cand([("구본권", 24, 100, 60), (BODY, 16, 100, 40)])
    scrap = _cand([("ud", 30, 100, 60), (BODY, 16, 100, 60)] + B)
    book = [author] + _book(["2 인간을 만든 능력"] + NAMES) + [scrap, _book(["메타인지의 힘"])[0]]
    raws = ["구본권" + NL + "본문이다."] + [t + NL + "본문이다." for t in ["2 인간을 만든 능력"] + NAMES]
    raws += ["ud" + NL + "본문", "메타인지의 힘" + NL + "초판 1쇄 발행 2023년"]
    toc = [{"level": 1, "title": "1장 시작", "page": 1}, {"level": 2, "title": "1 보이는 세계", "page": 2}]
    got = {e["title"]: e["level"] for e in ph.apply(raws, book, toc)[1]}
    assert got["2 인간을 만든 능력"] == 2 and got[NAMES[0]] == 3
    assert not {"구본권", "ud", "메타인지의 힘"} & set(got)


def test_title_already_placed_by_toc_is_not_set_twice():
    toc = [{"level": 1, "title": "2 성공은 왜 지속되기 어려운가", "page": 1}]
    raws = ["# 2 성공은 왜 지속되기 어려운가" + NL + "본문이다.", "2 성공은왜 지속되기 어려운가" + NL + "본문이다."]
    raws += [t + NL + "본문이다." for t in NAMES]
    _, entries = ph.apply(raws, _book(["첫 쪽", "2 성공은왜 지속되기 어려운가"] + NAMES), toc)
    assert sum("성공은" in e["title"] for e in entries) == 1 and set(NAMES) <= {e["title"] for e in entries}


def test_counted_things_are_not_numbered_titles():
    assert ph._NO_RE.match("2 인간을 만든 능력") and not ph._NO_RE.match("24 개보다 6개") and not ph._NO_RE.match("3가지 이유")
