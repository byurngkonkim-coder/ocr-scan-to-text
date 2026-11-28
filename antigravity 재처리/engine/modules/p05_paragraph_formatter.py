# -*- coding: utf-8 -*-
"""[종류 5] 끊어진 단어·단락 연결 및 가독성 줄바꿈 모듈 (p05_paragraph_formatter.py).

기능:
1. 과분절(끊어진 단어·어미·조사) 병합 ('스 코들 랜드' → '스코틀랜드', '마 키 아 밸리' → '마키아벨리', '생각 되는' → '생각되는', D-11 어미 결합)
2. 문장 중간 줄바꿈 시 하이픈 오인식으로 생긴 가짜 목록 줄('- 대통령...') 앞 문장 연결
3. [p.N] 쪽 표지나 빈 줄(\n\n) 너머로 문장 중간에서 끊긴 단락 연결 ([p.N] 표지는 문단 경계에 보존)
4. 서술문 끝에 마침표 없이 이어진 직접 대화문("…") 단락 분리 및 750자 이상 장문 벽돌 문단의 담화 전환어 경계 가독성 줄바꿈 추가
"""
from __future__ import annotations

import re
from core import korean_corrector, text_cleaner
from modules import paths

BROKEN_WORD_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"스\s*코들\s*랜드"), "스코틀랜드"),
    (re.compile(r"마\s*키\s*아\s*[밸벨]\s*리"), "마키아벨리"),
    (re.compile(r"발타자르\s*그라\s*시\s*안"), "발타자르 그라시안"),
    (re.compile(r"(?<!발타자르 )그라\s+시안|그라시\s+안"), "그라시안"),
    (re.compile(r"생각\s+(되는|된다|되던|되고|되며|했다|한다)"), r"생각\1"),
    (re.compile(r"토대\s+로\s*하고"), "토대로 하고"),
    (re.compile(r"토대\s+로(?=[ \t.,?!])"), "토대로"),
    (re.compile(r"전\s+방위적"), "전방위적"),
    (re.compile(r"강\s+준만"), "강준만"),
    (re.compile(r"퍼피도\s+그서비스"), "퍼피 도그 서비스"),
    (re.compile(r"않\s+(?=[가-힣])"), "않"),
    (
        re.compile(
            r"([가-힣]{2,})\s+(니라|리라|리요|로다|도다|노라|소서|이까|께서|더라|시되|시고|시며|시니|거니와|나이다|리이다|니이다|이니라|느니라|지니라|지어다|사오니|옵소서|시니라|하니라|하시며|리로다|려니와|본적인)(?=[.,!?~'\"\s\)\]]|$)"
        ),
        r"\1\2",
    ),
    (
        re.compile(r"([가-힣0-9])\s+(에게|에게는|에게서|에게도|에서는|에서도)"),
        r"\1\2",
    ),
]

for (_w1, _w2), _combined in korean_corrector._COMMON_SPLIT_PAIRS.items():
    BROKEN_WORD_PATTERNS.append((
        re.compile(
            rf"(^|[\s\[\(\"'가-힣]){re.escape(_w1)}\s+{re.escape(_w2)}(?=[.,!?\s\)\"'\]가-힣]|$)"
        ),
        rf"\1{_combined}",
    ))

_TERMINAL_END_RE = re.compile(
    r'(?:[.?!…:;"”’\)\]\}>〉》」』]|(?:다|까|요|라|자|네|지|군|음|함|됨|장|부|편|절))\s*$'
)
_PROSE_END_RE = re.compile(r'(?:다|까|요)[.?!…"”’\)]?\s*$')
_SPECIAL_START_RE = re.compile(
    r'^(?:[#>\-\*•|]|\[p\.\d+\]|\[페이지\s*\d+\]|\d+[.)]\s|[①-⑳]|[가-하][.)]\s|["“‘\'《〈「『])'
)


def _is_special_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    return bool(_SPECIAL_START_RE.match(s)) or paths.is_protected_line(s)


def merge_broken_words(body: str) -> tuple[str, int]:
    """줄 내부에서 과분절된 단어·어미·조사를 병합한다 (줄 수 불변)."""
    changes = 0
    lines = body.split("\n")
    out_lines = []
    for ln in lines:
        if paths.is_protected_line(ln):
            out_lines.append(ln)
            continue
        cur = ln
        for pat, rep in BROKEN_WORD_PATTERNS:
            cur, k = pat.subn(rep, cur)
            changes += k
        out_lines.append(cur)
    return "\n".join(out_lines), changes


def join_broken_paragraphs_and_bullets(body: str) -> tuple[str, int]:
    """끊어진 문장·단락 및 가짜 하이픈 목록 줄을 연결한다."""
    changes = 0
    lines = body.split("\n")
    out_lines = []
    i = 0
    n = len(lines)
    while i < n:
        cur = lines[i]
        if (
            i + 1 < n
            and cur.strip()
            and not _is_special_line(cur)
            and not _TERMINAL_END_RE.search(cur.strip())
        ):
            nxt = lines[i + 1].strip()
            if nxt.startswith("- ") and len(nxt) > 5:
                prev_bullet = bool(out_lines and out_lines[-1].strip().startswith("- "))
                next_bullet = bool(i + 2 < n and lines[i + 2].strip().startswith("- "))
                if not prev_bullet and not next_bullet:
                    out_lines.append(cur.rstrip() + " " + nxt[2:].lstrip())
                    changes += 1
                    i += 2
                    continue
        out_lines.append(cur)
        i += 1

    body = "\n".join(out_lines)

    # [p.N] 쪽 표지 너머로 끊긴 미완결 문장 병합 ([p.N]은 문단 직후에 보존)
    def _join_across_page(m: re.Match) -> str:
        nonlocal changes
        left = m.group(1).rstrip()
        pmark = m.group(2).strip()
        right = m.group(3).lstrip()
        if _is_special_line(left.split("\n")[-1]) or _is_special_line(right):
            return m.group(0)
        if _TERMINAL_END_RE.search(left):
            return m.group(0)
        changes += 1
        return f"{left} {right}\n{pmark}"

    body = re.sub(
        r"([^\n]+)\n+(\[p\.\d+\])\n+([^\n]+)",
        _join_across_page,
        body,
    )

    # 빈 줄(\n\n) 너머로 문장 중간에서 끊긴 산문 단락 병합
    paras = body.split("\n\n")
    merged_paras = []
    idx = 0
    while idx < len(paras):
        p = paras[idx]
        p_strip = p.strip()
        if (
            idx + 1 < len(paras)
            and p_strip
            and not _is_special_line(p_strip.split("\n")[-1])
            and len(p_strip) >= 15
            and not _TERMINAL_END_RE.search(p_strip)
        ):
            nxt_p = paras[idx + 1].strip()
            if (
                nxt_p
                and not _is_special_line(nxt_p)
                and _PROSE_END_RE.search(nxt_p.split("\n")[0])
            ):
                merged_paras.append(p.rstrip() + " " + nxt_p.lstrip())
                changes += 1
                idx += 2
                continue
        merged_paras.append(p)
        idx += 1

    body = "\n\n".join(merged_paras)
    body, n_josa = text_cleaner.join_josa_paragraphs(body)
    changes += n_josa
    return body, changes


def readable_paragraph_breaks(body: str) -> tuple[str, int]:
    """서술문 뒤 직접 대화문 분리 및 750자 이상 장문 벽돌 문단에 가독성 줄바꿈을 추가한다."""
    changes = 0
    body, k_dial = re.subn(
        r'([가-힣]*?(?:있었다|물었다|말했다|대답했다|소리쳤다|외쳤다|중얼거렸다|반문했다|되물었다|덧붙였다))\.?[ \t]+(["“][^"”\n]{8,}["”])(?=\s*\n|$)',
        r"\1.\n\n\2",
        body,
    )
    changes += k_dial

    paras = body.split("\n\n")
    out_paras = []
    discourse_re = re.compile(
        r"(?<=[다까요]\.)\s+(?=(?:하지만|그러나|그런데|한편|반면|결국|따라서|그러므로|이처럼|다시 말해|예를 들어|예컨대|어느 날|그날 이후|그 후)\s)"
    )
    for p in paras:
        if len(p) >= 750 and not _is_special_line(p):
            parts = discourse_re.split(p)
            if len(parts) > 1:
                rebuilt = []
                buf = parts[0]
                for seg in parts[1:]:
                    if len(buf) >= 250 and len(seg) >= 180:
                        rebuilt.append(buf.strip())
                        buf = seg
                        changes += 1
                    else:
                        buf = buf + " " + seg
                if buf.strip():
                    rebuilt.append(buf.strip())
                out_paras.append("\n\n".join(rebuilt))
                continue
        out_paras.append(p)

    res = "\n\n".join(out_paras)
    res = re.sub(r"\n{3,}", "\n\n", res)
    return res, changes


def apply_paragraph_formatting(body: str, allow_line_changes: bool = True) -> tuple[str, int]:
    """단어·단락 연결 및 가독성 줄바꿈을 적용하고 (결과본, 변경 건수)를 반환한다."""
    if not body:
        return body, 0
    total_changes = 0
    if allow_line_changes:
        body, c1 = join_broken_paragraphs_and_bullets(body)
        total_changes += c1
    body, c2 = merge_broken_words(body)
    total_changes += c2
    if allow_line_changes:
        body, c3 = readable_paragraph_breaks(body)
        total_changes += c3
    return body, total_changes
