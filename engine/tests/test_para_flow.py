"""문단 흐름 R-22 — 뭉친 문단은 원문 들여쓰기 자리에서 나누고, 끊긴 문장은 잇는다(2026-12-26)."""
import pytest

from core import para_flow
from core import para_flow as pf

NL = chr(10)
BR = NL * 2
RAW = [NL.join([
    "  그 다음 산장까지 서너 시간 올라갔는데 선생들이 불평을 하는 거예요",
    "  왜 아침부터 끌고 가냐고 하면서 모두가 투덜거리며 길을 나섰습니다 그래서",
    "저는 아무 말도 하지 않고 앞장서서 걸었고 모순은 서로 구분되는 개념이",
    "다. 사전에서는 그 뜻을 조금 다르게 풀이한다고 적어 두었다.",
])]


def test_glued_paragraph_is_split_at_indent():
    text = "그 다음 산장까지 서너 시간 올라갔는데 선생들이 불평을 하는 거예요왜 아침부터 끌고 가냐고 하면서 모두가"
    out, n_split, n_join = pf.fix_flow(text, pf.read_flow(RAW))
    assert out.split(BR)[1].startswith("왜 아침부터") and (n_split, n_join) == (1, 0)


def test_subtitle_does_not_stick_to_paragraph_that_lost_its_period():
    """판독이 문단 끝 마침표를 놓치면 다음 소제목이 그 문단에 붙는다."""
    full = "사람은 저마다 다른 까닭으로 움직이며 그 까닭을 스스로 알지 못할 때도 많다고 합니다"
    body = "감정에도 합리적인 것과 불합리한 것이 있습니다."
    for title in ("감정의 합리성 판단하기", "핵심 요약"):
        flow = pf.read_flow([NL.join([full, full, title, "  " + body])])
        for gap in (BR, " "):
            out, n, _ = pf.fix_flow(f"{full} {full} {title}{gap}{body}", flow)
            assert out == f"{full} {full}{BR}{title}{BR}{body}" and n


def test_last_short_line_of_paragraph_is_not_a_subtitle():
    """문단의 짧은 마지막 줄은 소제목이 아니다 — '…예상보다 / 비용이 커진다는 사실'."""
    for first, last in (("이 방법을 쓰면 처음에 세운 계획과 예상보다", "비용이 훨씬 커진다는 사실"),
                        ("그 사람은 아침마다 신문을 읽고 하루를 시작하곤 했습니다", "그리고 저녁에는"),
                        ("그 사람은 아침마다 신문을 읽고 하루를 시작하곤 했습니다", "그는 늘 그랬습니다")):
        page = NL.join([first, last, "  그래서 우리는 다른 방법을 찾아야 합니다."])
        assert not {s for s in pf.read_flow([page]).starts if s[1].startswith(pf._han(last)[:2])}


def test_broken_sentence_is_joined():
    text = "앞장서서 걸었고 모순은 서로 구분되는 개념이" + BR + "다. 사전에서는 그 뜻을"
    out, _, n = pf.fix_flow(text, pf.read_flow(RAW))
    assert n == 1 and BR not in out
    if pf.spacing.is_available():
        assert "개념이다. 사전에서는" in out


def test_words_are_joined_with_space():
    text = "길을 나섰습니다 그래서" + BR + "저는 아무 말도 하지 않고 앞장서서"
    assert pf.fix_flow(text, pf.read_flow(RAW))[0] == "길을 나섰습니다 그래서 저는 아무 말도 하지 않고 앞장서서"


def test_unmatched_text_is_kept():
    flow = pf.read_flow(RAW)
    for keep in ("전혀 다른 글 하나" + BR + "또 다른 글 하나", "# 1장 구분되는 개념이" + BR + "다. 사전에서는",
                 "| 구분되는 개념이 |" + BR + "다. 사전에서는", "선생들이 불평을" + BR + "왜 아침부터 끌고 가냐고"):
        assert pf.fix_flow(keep, flow) == (keep, 0, 0)


def test_short_lines_of_poem_are_not_joined():
    poem = [NL.join(["나는 바람을 보았다", "산 위에 서서 오래", "그대를 기다리며 나는", "노래를 부르네"])]
    text = "산 위에 서서 오래" + BR + "그대를 기다리며 나는"
    assert pf.fix_flow(text, pf.read_flow(poem)) == (text, 0, 0)


def test_letters_never_change():
    text = "하는 거예요왜 아침부터 끌고 가냐고 하면서" + BR + "구분되는 개념이" + BR + "다. 사전에서는 그 뜻을"
    out = pf.fix_flow(text, pf.read_flow(RAW))[0]
    assert "".join(out.split()) == "".join(text.split())


def test_short_first_line_beside_ornament_is_joined():
    """꼭지 첫 줄은 그림 옆이라 짧다('…궁극의 지점이자 뱃사람' / '들의 길잡이였던…') — 들여쓰기를 쓰는 책에서만."""
    body = "들의 길잡이였던 방향 찾기의 절대 기준이었다 그 뒤로 여러 탐험가가 북쪽을 향해 배를 몰았고 많은 이가 돌아오지 못했다"
    page = NL.join(["북극점 정복의 기록", "북극은 나침반이 가리키는 궁극의 지점이자 뱃사람", body])
    text = "가리키는 궁극의 지점이자 뱃사람" + BR + body
    many = [NL.join(["  들여쓴 문단의 첫 줄이 여기에 있다."] * 40)]
    assert pf.fix_flow(text, pf.read_flow([page] + many))[2] == 1
    assert pf.fix_flow(text, pf.read_flow([page]))[2] == 0
    assert "기록" + BR in pf.fix_flow("북극점 정복의 기록" + BR + "북극은 나침반이 가리키는 궁극의", pf.read_flow([page] + many))[0]


def test_verse_reference_at_line_end_survives():
    from core import noise_rules as nr
    for line in ('오직 능력에 있음이라"(고전 4:20).', "태초에 천지를 창조하시니라(창 1:1-3)", "그의 책에서 인용했다(홍길동 1997)."):
        assert nr.clean_page(line) == line
    assert "x -" not in nr.clean_page("나는 항상 선택의 순간에 서 있었다 x - ~ ^")


def test_deep_first_line_ending_with_comma_is_joined():
    # 메타인지의힘 75쪽 — 첫 줄이 오른쪽으로 깊게 들어가 짧고 쉼표로 끝난다
    from core import para_flow
    first = "보이지 않는 것이 개인과 사회를 움직이는 거대한 힘이기는 하지만,"
    second = "그래도 사람은 눈에 보이는 것의 영향에서 좀처럼 벗어날 수 없다. 하지만 보이지 않는 것의 중요성을 아는 사람들은 많다."
    raw = chr(10).join(["  들여 쓴 문단의 첫 줄이 여기에서 시작하여 이어집니다."] * 40 + ["  " + first, second])
    text = first + chr(10) * 2 + second
    assert para_flow.fix_flow(text, para_flow.read_flow([raw]))[0] == first + " " + second


def test_work_title_continues_sentence_but_caption_does_not():
    # 시네마명언1000 158쪽 — '…작품이 영화' / '<올드보이>입니다'. 그림 설명은 문장에 붙이지 않는다
    full = "감독은 복수 삼부작을 찍게 됩니다. 그중에서도 가장 유명하고 널리 알려진 작품이 영화"
    title = "<올드보이>입니다. 충격적인 비극과 반전을 포함하고 있는 이 작품은 화려한 미장센으로"
    caption = "<그림 2-1> 상품 도입의 옳고 그름을 포함한 다섯 가지 전략 대안의 예를 정리한 것으로"
    joined = pf.fix_flow(full + BR + title, pf.read_flow([full + NL + title]))
    assert joined == (full + " " + title, 0, 1)
    assert pf.fix_flow(full + BR + caption, pf.read_flow([full + NL + caption]))[2] == 0


# ── 소제목·그림 제목·이름 줄이 앞 문단에 붙던 네 갈래(2026-12-27, 75권) ──

_BODY = ["  소통이 막힌 조직에서는 윗사람의 뜻이 아래로 전해지지 않고 서로를 탓하기 바쁘며 일이 자꾸만 늦어지게 마련이고",
         "그래서 아무도 먼저 나서서 말하려 하지 않으며 회의를 거듭해도 정작 결정되는 것은 하나도 없는 채로 끝나 버리는"]


def _flow_case(last, line, below="  다음 문단은 이렇게 들여쓴 줄로 시작해서 오른쪽 끝까지 길게 이어지는 평범한 본문이다.", rows=None):
    """붙어 버린 글을 원문 줄 모양으로 다시 나눈 결과."""
    raw = "\n".join(_BODY + [last, line, below])
    glued = " ".join(l.strip() for l in _BODY + [rows or last, line.lstrip("•●")])
    return para_flow.fix_flow(glued + "\n\n" + below.strip(), para_flow.read_flow([raw]))[0].split("\n\n")


@pytest.mark.parametrize("last, line", [
    ("통로가 막혀 있는 경우다", "소통이 그럭저럭 되는 단계"),            # 말끝 목록에 없던 종결
    ("시간이 걸렸다고 볼 수 있습니다", "도덕이 감정에 관여한다면"),       # 소제목이 '…면'·'…가'로 끝남
    ("자세하게 이야기를 나누겠습니다", "철학과 과학은 어떻게 다른 걸까?"),
    ("아무래도 괜찮다", "5. 파트너의 호감을 얻는다"),                    # 번호·영문으로 시작 — 번호도 함께 옮긴다
    ("틀렸다고 봐도 무방하다", "5점진적으로 접근하라"),
    ("우울증이 되기도 한다", "②발산해서 표현하기"),
    ("이것만 설명한다", "BSC와 보상 간의 연계"),
    ("그대로 섭취할 수 있는 식품", "그림 28. 가정간편식의 범위"),        # 그림 제목은 앞줄이 문장이 아니어도
    ("재미있는 책도 많고요", "●이준민"),                                 # 글머리 기호가 앞 단계에서 지워진 이름 줄
])
def test_standing_line_leaves_the_paragraph_before(last, line):
    out = _flow_case(last, line)
    assert out[1] == line.lstrip("•●") and out[0].endswith(last) and len(out) == 3


@pytest.mark.parametrize("last, line", [
    ("절망의 세대가 되어", "가고 있다"),                                  # 짧아도 문장이 안 끝났다
    ("이 사실을 잘 보여주는", "그림 5에서 알 수 있다"),                   # 본문 속 그림 이야기
    ("나는 저술가 정도면 충분하다고 여기며 살아왔고 그동안 써 온 글들이 나를 여기까지 데려왔다 어쨌든 사", "람들이 작가라고 생각한다"),
    ("집안의 제사에 쓴 고기는 하루를 넘기지 않는다고 하였으니 이는 예를 지키는 일이라서 결코 가볍지 않아", "요"),
])
def test_running_sentence_stays_in_one_paragraph(last, line):
    assert len(_flow_case(last, line)) == 2


def test_bulleted_names_become_separate_lines():
    names = ["•한국문인협회 회원", "•수필문학회 이사", "•장로문인회 이사"]
    raw = "\n".join(_BODY + ["동아대학교 철학과 졸업"] + names)
    glued = " ".join(l.strip("• ") for l in _BODY + ["동아대학교 철학과 졸업"] + names)
    out = para_flow.fix_flow(glued, para_flow.read_flow([raw]))[0].split("\n\n")
    assert out[1:] == [n[1:] for n in names]
