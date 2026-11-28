# -*- coding: utf-8 -*-
"""[종류 3] 띄어쓰기 및 문장 경계 교정 모듈 (p03_spacing_corrector.py).

기능:
1. 문장 종결어미 뒤 마침표·공백 누락 복원 ('된다본문에서는' → '된다. 본문에서는', '없었다 진정으로' → '없었다. 진정으로')
2. 보조용언·의존명사·인용부호 경계 띄어쓰기 ('수없는' → '수 없는', '잃기도한다' → '잃기도 한다', '잘알고' → '잘 알고')
3. text_cleaner.space_glued_marks 및 korean_corrector.split_concatenated_korean 적용
4. Kiwi 형태소 분석(조사 JKS/JKO/JKB/JX 경계 + 후속 체언/용언) 기반 장문 붙임 어절 분리 (전역 캐시 적용)
"""
from __future__ import annotations

import re
from core import korean_corrector, spacing, text_cleaner
from modules import paths

RUNON_AND_SPACE_PATTERNS: list[tuple[re.Pattern, str]] = [
    # 종결어미 뒤 공백만 있고 마침표 없이 접속부사·주어로 이어지는 문장 경계 복원
    (
        re.compile(
            r"([가-힣]{2,}(?:했다|였다|됐다|되었다|한다|된다|있다|없다|이다|같다|싶다|않다|못했다|않았다|바란다|부른다|보인다|말한다|생각한다|주장한다|강조한다|전한다|밝혔다|덧붙였다|유명하다))([ \t]+)(하지만|그러나|그런데|따라서|그래서|그러므로|즉|또한|물론|결국|마침내|어느\s+날|어떤\s+사람|우리[는가]|사람들[은이]|독자들[은이]|본문[에은]|진정으로|소위\s+말하는|왜냐하면|예컨대|예를\s+들어|반면|한편|게다가|더구나|아울러|특히|실제로|사실\s+|문명[은이]|역사[는가])"
        ),
        r"\1.\2\3",
    ),
    # 종결어미에 바로 붙은 다음 문장 시작어 분리 및 마침표 삽입
    (
        re.compile(
            r"([가-힣]*?(?:했다|였다|됐다|되었다|한다|된다|있다|없다|이다|갔다|지었다|보였다|들렸다|느꼈다|만났다|떠났다|남았다|나왔다|들어갔다|말했다))(본문에서[는도]|그는\s|그녀는\s|그들은\s|이것은\s|하지만\s|그러나\s|그런데\s|따라서\s|그래서\s)"
        ),
        r"\1. \2",
    ),
    # 보조용언·의존명사·부사 띄어쓰기 (인용부호 규칙보다 먼저 실행)
    (
        re.compile(
            # '수밖에' 는 한 낱말('밖에' 는 조사) — '수 밖에' 로 띄우던 것을 뺐다(2026-11-15, 6,048곳 오교정)
            r"(?<=[가-힣]\s)수(없는|있는|있을|없을|있었|없었|있던|없던)"
        ),
        r"수 \1",
    ),
    (
        re.compile(
            r"([가-힣]{1,})(기도|지는|지도|게도)(한다|했다|하였다|된다|됐다|않다|않는다|않았다)"
        ),
        r"\1\2 \3",
    ),
    (
        re.compile(
            r"([가-힣]{2,}시)(키려고|키고자|켜야|키면|키지)(한다|했다|할|합니다)"
        ),
        r"\1\2 \3",
    ),
    (
        re.compile(
            # '잘하다' 는 한 낱말 — 하는·하고·한다·했다 를 띄우던 것을 뺐다(2026-11-15, 2,143곳 오교정)
            r"(?<![가-힣])잘(알고|모르고|알지|되지)(?=[ \t.,?!]|$)"
        ),
        r"잘 \1",
    ),
    # 한글 종결어미 뒤에 영단어(4자 이상)가 마침표 없이 바로 붙은 경우 ('쓴다dog-whistle')
    (
        re.compile(
            r"([가-힣]{2,}(?:했다|였다|됐다|되었다|한다|된다|있다|없다|이다|쓴다|말한다|부른다))([a-zA-Z]{4,})"
        ),
        r"\1. \2",
    ),
    # 마침표 뒤 공백 누락 ('분석했다.stilted는', '말했다.그는').
    # 곧은 따옴표(" ')는 여는 것인지 닫는 것인지 알 수 없어 뺐다 — '당연합니다."' 를 '당연합니다. "' 로
    # 띄우던 오교정(2026-11-15, 19,077곳). 여는 둥근 따옴표(“ ‘)와 책 괄호만 띄운다
    (
        re.compile(
            r"([가-힣]{2,}(?:다|까|요))\.(?=[가-힣A-Za-z“‘《〈「『])"
        ),
        r"\1. ",
    ),
    # 인용부호 앞뒤 붙임 어절 분리
    (
        re.compile(
            r"([가-힣]{2,}(?:은|는|이|가|을|를|의|에|로|도|만|한|된|인|할|하는|말하는))[ \t]*([‘'\"“][가-힣A-Za-z0-9\s]{1,20}[’'\"”])"
        ),
        r"\1 \2",
    ),
    # 2026-11-15 뺀 규칙: 닫는 따옴표 뒤 조사 띄움 ("'발전'에 대한" → "'발전' 에 대한", 728곳 오교정 —
    # 조사는 앞말에 붙여 쓴다)
    (re.compile(r"(['’\"”])(을|를|이|가|은|는)(받을|할|한|하는)"), r"\1\2 \3"),
    # 빈발 고유명사·명사 붙임 분리 (뒤에 조사가 아닌 일반 어휘가 붙은 경우만 분리)
    (re.compile(r"스코틀랜드(?!(?:에서|에는|에도|에|의|와|과|로|으로|를|은|는|이|가|도|만|인))(?=[가-힣]{2,})"), "스코틀랜드 "),
    (re.compile(r"프랭클린\s*루스벨트"), "프랭클린 루스벨트"),
    (re.compile(r"대통령프랭클린"), "대통령 프랭클린"),
    (re.compile(r"출신인팔라가"), "출신인 팔라가"),
    (re.compile(r"소설가홍형진은"), "소설가 홍형진은"),
    (re.compile(r"실수로팔라를휴가지에"), "실수로 팔라를 휴가지에"),
    (re.compile(r"북태평양알류산"), "북태평양 알류산"),
    (re.compile(r"뒤이상한"), "뒤 이상한"),
    (re.compile(r"받을\s+때무릎을"), "받을 때 무릎을"),
    (re.compile(r"독자들이발타자르"), "독자들이 발타자르"),
]

_GLUED_JOSA_TOKEN_RE = re.compile(
    r"(?<![가-힣])[가-힣]{2,}(?:을|를|은|는|이|가|에게|에서|으로|로|과|와|도|만)[가-힣]{3,}(?![가-힣])"
)
_TOKEN_CACHE: dict[str, str] = {}
_CONTENT_NEXT_TAGS = {"NNG", "NNP", "NP", "NR", "MAG", "MM", "VV", "VA", "XR"}


def split_glued_josa_tokens(text: str) -> tuple[str, int]:
    """6~16자 한글 붙임 어절 내부의 조사+내용어 경계를 Kiwi 형태소 분석으로 안전하게 띄운다."""
    if not spacing.is_available():
        return text, 0
    kiwi = spacing._get()
    count = 0

    def _repl(m: re.Match) -> str:
        nonlocal count
        w = m.group(0)
        if len(w) < 6 or len(w) > 16:
            return w
        if w in _TOKEN_CACHE:
            cached = _TOKEN_CACHE[w]
            if cached != w:
                count += 1
            return cached
        toks = kiwi.tokenize(w)
        if len(toks) < 3:
            _TOKEN_CACHE[w] = w
            return w
        splits = []
        for a, b in zip(toks, toks[1:]):
            pos = a.start + a.len
            if (
                pos == b.start
                and 2 <= pos <= len(w) - 2
                and a.tag in ("JKS", "JKC", "JKO", "JKB", "JX", "JC")
                and b.tag in _CONTENT_NEXT_TAGS
            ):
                splits.append(pos)
        if not splits:
            _TOKEN_CACHE[w] = w
            return w
        parts = []
        prev = 0
        for s_pos in splits:
            parts.append(w[prev:s_pos])
            prev = s_pos
        parts.append(w[prev:])
        candidate = " ".join(parts)
        if kiwi.analyze(candidate)[0][1] >= kiwi.analyze(w)[0][1] - 0.5:
            _TOKEN_CACHE[w] = candidate
            count += 1
            return candidate
        _TOKEN_CACHE[w] = w
        return w

    out = _GLUED_JOSA_TOKEN_RE.sub(_repl, text)
    return out, count


def apply_spacing_correction(body: str) -> tuple[str, int]:
    """본문의 띄어쓰기 및 문장 경계를 교정하고 (교정본, 변경 건수)를 반환한다."""
    if not body:
        return body, 0

    changes = 0
    lines = body.split("\n")
    out_lines = []

    for ln in lines:
        if paths.is_protected_line(ln):
            out_lines.append(ln)
            continue
        cur = ln
        for pat, rep in RUNON_AND_SPACE_PATTERNS:
            cur, k = pat.subn(rep, cur)
            changes += k

        cur, k_mark = text_cleaner.space_glued_marks(cur)
        changes += k_mark

        prev = cur
        cur = korean_corrector.split_concatenated_korean(cur)
        if cur != prev:
            changes += 1

        cur, k_josa = split_glued_josa_tokens(cur)
        changes += k_josa

        cur = re.sub(r"(?<=\S) {2,}", " ", cur)
        out_lines.append(cur)

    return "\n".join(out_lines), changes
