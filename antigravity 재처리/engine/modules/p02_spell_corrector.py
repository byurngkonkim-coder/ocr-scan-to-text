# -*- coding: utf-8 -*-
"""[종류 2] 맞춤법 및 OCR 오탈자 교정 모듈 (p02_spell_corrector.py).

기능:
1. 문맥 기반 고빈도 OCR 오인식 교정 (언짢은, 의지해 걷, 바꿀 때, 낭비 혐의, 뽐내고, 무릎을 꿇고, 훔쳤, 다윈의 이론 등)
2. korean_corrector.fix_ocr_quotes_and_symbols (66/99 따옴표 오인식 복원)
3. korean_corrector.fix_spelling_and_typos (TYPO_DICT·되/돼·안/않·-ㄹ게 등 맞춤법 및 종결어미 디→다 복원)
4. user_typos.tsv 사용자 오타 사전 일괄 반영

옛 루트 rules.txt(정규식 맞춤법 규칙)는 쓸 만한 규칙을 모두 korean_corrector 로 옮긴 뒤 _백업 으로 치워
읽지 않는다(2026-11-14·15).
"""
from __future__ import annotations

import re
from core import korean_corrector, user_typos
from modules import paths

CONTEXT_OCR_TYPOS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"언짧([은아았게고던지])"), r"언짢\1"),
    (re.compile(r"의지혜(?=\s*걷)"), "의지해"),
    (re.compile(r"바끌\s+(때|수|것)"), r"바꿀 \1"),
    (re.compile(r"낭비험의"), "낭비 혐의"),
    (re.compile(r"지금\s+험의\s+때문"), "지금 혐의 때문"),
    (re.compile(r"뽑내([고며는던자지])"), r"뽐내\1"),
    (re.compile(r"무릎(을)?\s*끓([고었으며는던자])"), r"무릎\1 꿇\2"),
    (re.compile(r"홈(쳤|쳐|친|치며|치고)"), r"훔\1"),
    (re.compile(r"(찰스\s*)?다원의\s+(이론|진화론|종의)"), r"\1다윈의 \2"),
    (re.compile(r"찰스\s+다원"), "찰스 다윈"),
    (re.compile(r"새로문\s+매카시즘"), "새로운 매카시즘"),
    (re.compile(r"대해한\s+말이다"), "대해 한 말이다"),
    (re.compile(r"마키아밸리"), "마키아벨리"),
]


def apply_spell_correction(body: str) -> tuple[str, int]:
    """본문의 맞춤법 및 OCR 오탈자를 교정하고 (교정본, 변경 건수)를 반환한다."""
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
        for pat, rep in CONTEXT_OCR_TYPOS:
            cur, k = pat.subn(rep, cur)
            changes += k

        prev = cur
        cur = korean_corrector.fix_ocr_quotes_and_symbols(cur)
        cur = korean_corrector.fix_spelling_and_typos(cur)
        if cur != prev:
            changes += 1
        out_lines.append(cur)

    res = "\n".join(out_lines)
    res, n_ut = user_typos.apply(res)
    changes += n_ut
    return res, changes
