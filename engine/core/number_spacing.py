"""숫자와 글자 사이 띄어쓰기 R-21 — 2026-12-26.

실측(결과 61권): '웃으면3분간'·'하루2번씩1주일을'·'2주동안'·'91%증가' 처럼 숫자 둘레가 붙은 채 남았다.
R-17(spacing)은 한글만 이어진 덩어리를, R-19(punct_spacing)는 부호 둘레를 봐서 숫자 옆은 어느 쪽도 보지 않았다.

공백을 넣기만 한다. 숫자와 단위는 붙여 둔다('3분'·'2,300명') — 맞춤법이 허용하고 원문도 대개 그렇다.
  - 글자 뒤 숫자: 숫자 뒤에 세는 말이 있을 때만. '코로나19'·'아이폰6'·'예제0' 같은 이름·번호표는 그대로.
  - '제1부'·'제2차' 의 '제' 는 접두사라 붙여 둔다('이제500번' 은 띄운다).
  - 단위 뒤: '동안·이상·이후·안에·전·후·때' 처럼 늘 띄어 쓰는 말만.
"""
from __future__ import annotations

import re

from core import punct_spacing, spacing

_UNIT = (r"(?:년|개월|월|일|주일|주|시간|시(?!리즈)|분|초|세기|명|개|가지|번|살|세|퍼센트|프로(?![가-힣])|%|원|달러|엔|유로|"
         r"[십백천만억조]|배|권|장|절|쪽|페이지|단계|차례|회(?![장사의])|위|층|킬로|미터|센티|그램|톤|마리|곳|건|종|편|평|학년|인(?!치|텔)|호|막|"
         r"문제|가구|그루|잔|병|척|km|kg|cm|mm)")
_NUM = r"\d+(?:[,.]\d+)*(?:\s?[~∼\-]\s?\d+(?:[,.]\d+)*)?"
_BEFORE_RE = re.compile(rf"([가-힣]+)(?={_NUM}{_UNIT})")
# '제' 로 끝나는 말은 '이제' 처럼 흔한 낱말만 띄운다 — '14일제13-529호' 의 '제' 는 접두사
_KEEP_WORD = re.compile(r"(?:(?<![이어실경문과숙])제|코로나|그림|도표|^표|예제)$")
_FRACTION_RE = re.compile(r"(?<=\d분의)(?=\d)")
_END = r"(?=[\s,.!?)\]’”'\"]|$|에|의|까지|부터|이나|이면|으로|에는|처럼|보다|이다|입니다|은|는|이|가|을|를|도)"
_AFTER_RE = re.compile(
    rf"(?<=\d)((?:[십백천만억조]*(?:년|개월|월|일|주일|주|시간|시|분|초|세기|명|개|가지|번|살|세|퍼센트|원|달러|배|권|장|쪽|회|위|인)|%|[십백천만억조]+)?)"
    rf"(?=(?:동안|이상|이하|이후|이전|이내|미만|남짓|정도|안에|만에(?=[\s,.]))|(?:전|후|뒤|때|중){_END})")
_PERCENT_RE = re.compile(r"(?<=\d)%(?=[가-힣])")


def _before(m: re.Match) -> str:
    return m.group() if _KEEP_WORD.search(m.group(1)) else m.group() + " "


def _after(m: re.Match) -> str:
    unit, rest = m.group(1), m.string[m.end():]
    # 단위가 없으면 '3이상'·'500이하' 만 — '2정도'·'5전'(다섯 번째 싸움)·'10만에' 는 뜻이 갈린다
    if (not unit or re.fullmatch(r"[십백천만억조]+", unit)) and not re.match(r"이상|이하|미만", rest):
        return m.group()
    # '3일중'(사흘 중) 은 띄우고 '3년이상' 도 — '3명이 상을' 처럼 조사 '이' 뒤 '상' 은 이상 뒤에 글자가 더 온다
    if re.match(r"이(?:상|하|전|후|내)(?:[한해하적]|[가-힣]{2,}다)", rest):
        return m.group()
    return m.group() + " "


def _percent(m: re.Match) -> str:
    rest = m.string[m.end():m.end() + 12].split()[0]
    return "% " if punct_spacing._attached_len("퍼센트", rest) == 0 else "%"


def space_numbers(line: str) -> str:
    """한 줄의 숫자 둘레에 빠진 공백을 넣는다."""
    if not re.search(r"\d", line):
        return line
    line = _BEFORE_RE.sub(_before, line)
    line = _FRACTION_RE.sub(" ", line)
    line = _AFTER_RE.sub(_after, line)
    return _PERCENT_RE.sub(_percent, line) if spacing.is_available() else line


def fix_number_spacing(text: str) -> tuple[str, int]:
    """(본문, 넣은 공백 수). 제목·표·쪽 표지·주석 줄은 건드리지 않는다."""
    lines, n = text.split("\n"), 0
    for i, line in enumerate(lines):
        if punct_spacing._SKIP_LINE.match(line):
            continue
        new = space_numbers(line)
        n += len(new) - len(line)
        lines[i] = new
    return "\n".join(lines), n
