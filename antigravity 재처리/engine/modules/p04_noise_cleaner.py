# -*- coding: utf-8 -*-
"""[종류 4] 스캔 노이즈 및 깨진 기호 제거 모듈 (p04_noise_cleaner.py).

기능:
1. 짝이 깨진 괄호 정규화 (<제목) → 〈제목〉, {제목) → 《제목》, 「제목>」 → 「제목」)
2. text_cleaner.repair_open_brackets (짝 없는 여는 '[' 낫표 오인식을 「…」로 복원)
3. 종결어미 뒤 마침표 대신 붙은 각주 번호 ('유명하다3 식당' → '유명하다. 식당')
4. # 머리말 / # 서문 직전 중복 추출된 에코 문단 제거
"""
from __future__ import annotations

import re
from core import text_cleaner
from modules import paths, p01_structure_reprocess

BRACKET_AND_NOISE_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"<([^>)\n]{2,45})\)(?=[가-힣\s.,?!]|$)"), r"〈\1〉"),
    (re.compile(r"\{([^})\n]{2,45})\)(?=[가-힣\s.,?!]|$)"), r"《\1》"),
    (re.compile(r"「([^」>\n]{2,45})>」"), r"「\1」"),
    # 2026-11-15 뺀 규칙(재처리본·결과 실측 오교정):
    #  - 따옴표·대괄호 짝 → 『』 ('"길 []이' → '『길 [』이', '실렸다."여성' → '실렸다.』여성')
    #  - 쉼표 뒤 숫자 지움 (',2등급' → ', 등급', '1,2,3,5번' → '1,2,3, 번' — 글자가 사라진다)
    # 종결어미 뒤 마침표 대신 붙은 각주 숫자 ('유명하다3 식당' → '유명하다. 식당')
    (
        re.compile(
            r"([가-힣]{2,}(?:하다|했다|였다|이다|있다|없다|된다|됐다|한다))\d\s+(?=[가-힣]{2,})"
        ),
        r"\1. ",
    ),
]


def apply_noise_cleaning(body: str, allow_line_changes: bool = True) -> tuple[str, int]:
    """스캔 노이즈 및 깨진 괄호를 정제하고 (정제본, 변경 건수)를 반환한다."""
    if not body:
        return body, 0

    changes = 0
    if allow_line_changes:
        body, n_echo = p01_structure_reprocess.drop_duplicate_pre_heading_echo(body)
        changes += n_echo

    lines = body.split("\n")
    out_lines = []
    for ln in lines:
        if paths.is_protected_line(ln):
            out_lines.append(ln)
            continue
        cur = ln
        for pat, rep in BRACKET_AND_NOISE_PATTERNS:
            cur, k = pat.subn(rep, cur)
            changes += k
        cur, k_brk = text_cleaner.repair_open_brackets(cur)
        changes += k_brk
        out_lines.append(cur)

    return "\n".join(out_lines), changes
