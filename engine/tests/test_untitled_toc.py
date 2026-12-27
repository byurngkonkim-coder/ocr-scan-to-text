"""목차 표시가 책마다 다르던 것 — '차례' 글자 없는 목록 쪽(경량문명의탄생)·여러 줄 장 표제(3분룰·불안세대), 2026-12-26."""
from core import text_cleaner as tc
from core import toc_ebook as te

NL = chr(10)
TOC = NL.join(["시대예보", "프롤로그", "피할 수 없는 문명의 가벼움", "제1장 경량문명의 출현", "모두 다 나름의 계획은 있었다",
               "제2장 경량문명의 양태", "미디어 산업의 변화", "제3장 경량조직의 법칙", "새로운 리더의 덕목"])
BODY = "문명은 언제나 무거운 것에서 가벼운 것으로 흘러왔다고 저자는 길게 설명하고 있으며 이 줄은 본문이다."


def test_list_page_without_title_is_toc():
    entries, idx = te.extract_titled(["표지", TOC, BODY, BODY])
    assert idx == [1] and entries[0]["title"].startswith("프롤로그")      # 첫 항목 앞 책 이름은 뗀다
    assert [e["title"] for e in entries if e["title"].startswith("제")] == [
        "제1장 경량문명의 출현", "제2장 경량문명의 양태", "제3장 경량조직의 법칙"]


def test_prose_about_chapters_is_not_toc():
    intro = NL.join(["1장 회사의 뜻을 설명한다.", "이 부분은 읽고 넘어가도 된다.", "2장 사람을 말한다.", "사람이 중요하다.",
                     "3장 일을 다룬다.", "일하는 법을 배운다.", "4장 결론을 낸다."])
    assert te.extract_titled(["표지", intro, BODY]) == ([], [])


def test_decorated_title_line():
    for t in ("|차례|", "—차레-", "C-O-N-T-E-N-T-S", "< 목 차 >"):
        assert te._is_title_line(t)
    assert not te._is_title_line("차례대로 읽는다")


PLATES = [NL.join(["제1장", "상대의", "머릿속을 바꾸는", "결정적 3분"]), BODY,
          NL.join(["제2장", "꼭말해야할", "단어를", "찾아라"]), BODY,
          NL.join(["3장", "발견 모드와 위험한 놀이의 필요성", "최근에 미국과 많은 서구 국가는 아동의 안전에 관해 서로 다른 길을 걸었다고 본다"])]


def test_plate_title_all_lines():
    assert tc.plate_titles(PLATES) == {"장1": ["상대의 머릿속을 바꾸는 결정적 3분"], "장2": ["꼭말해야할 단어를 찾아라"],
                                       "장3": ["발견 모드와 위험한 놀이의 필요성"]}


def test_inferred_heading_takes_whole_title_and_keeps_body():
    text = NL.join(["제1장", "", "상대의", "", "머릿속을 바꾸는", "", "결정적 3분 처음에는 누구나 떤다.", "", "본문 하나.", "",
                    "제2장", "", "꼭 말해야 할 단어를 찾아라 단어는 힘이 세다.", "", "본문 둘.", "",
                    "3장", "", "발견 모드와 위험한 놀이의 필요성 최근에 미국은 달라졌다."])
    out, entries = tc.infer_chapters(text, None, tc.plate_titles(PLATES))
    assert [e["title"] for e in entries] == ["제1장 상대의 머릿속을 바꾸는 결정적 3분", "제2장 꼭 말해야 할 단어를 찾아라",
                                             "3장 발견 모드와 위험한 놀이의 필요성"]
    for body in ("처음에는 누구나 떤다.", "단어는 힘이 세다.", "최근에 미국은 달라졌다."):
        assert body in out.split(NL)
    assert tc._alnum(out) == tc._alnum(text)                            # 글자는 하나도 빠지지 않는다


def test_reference_list_labels_are_not_chapters():
    text = NL.join(["1장", "", "시작", "", "2장", "", "가운데", "", "3장", "", "끝", "", "본문.", "",
                    "1장.", "", "<역사란 무엇인가>, 카", "", "2장", "", "1. https://example.com/a"])
    assert len(tc.infer_chapters(text)[1]) == 3


def test_plate_with_quote_first_has_no_title():
    assert tc.plate_titles([NL.join(["제1장", "“인용문이 먼저 온다"])]) == {}


def test_title_does_not_swallow_body_when_text_lost():
    lines = ["4장", "", "폭탄이 터진대도 즐거움은 있다 50세 이후의 삶에서"]
    assert tc._plate_from_body(lines, 0, "50! 폭탄이 터진대도 즐거움은 있다") == ("폭탄이 터진대도 즐거움은 있다", [])
    assert lines[2] == "50세 이후의 삶에서"
    assert tc._plate_from_body(["4장", "전혀 다른 본문이 이어진다"], 0, "즐거움은 있다") is None


def test_prologue_subtitle_is_one_entry():
    titles = [e["title"] for e in te.extract_titled(["표지", TOC, BODY])[0]]
    assert titles[:2] == ["프롤로그 피할 수 없는 문명의 가벼움", "제1장 경량문명의 출현"]
    plain = TOC.replace("피할 수 없는 문명의 가벼움", "추천의 글")
    assert [e["title"] for e in te.extract_titled(["표지", plain, BODY])[0]][:2] == ["프롤로그", "추천의 글"]


def test_stray_match_at_book_end_does_not_lose_the_rest():
    """'머리말' 이 본문 앞에서 다르게 읽혀 책 끝 출처의 '머리말' 과 맞아도 나머지 장은 제자리에 선다."""
    titles = ["머리말", "1장 바다", "2장 하늘", "3장 나무"]
    entries = [{"level": 1, "title": t, "page": None} for t in titles]
    pages = ["표지", "차례 쪽"] + [NL.join([t, BODY]) for t in titles[1:]] + [BODY] * 20 + [NL.join(["머리말", "출처 하나"])]
    stats = {}
    out = te.mark_titled(tc.mark_headings, pages, entries, [1], stats)
    assert stats["found"] >= 3 and len(out) == len(pages)
    for t, page in zip(titles[1:], out[2:5]):
        assert f"# {t}" in page
    assert all(e["page"] is None for e in entries) and te._ANCHOR not in NL.join(out)
