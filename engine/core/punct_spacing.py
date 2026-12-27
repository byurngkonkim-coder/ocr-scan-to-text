"""따옴표·괄호·의존명사 '수' 둘레의 띄어쓰기 R-19 — 2026-12-26.

실측(원본 PDF 와 결과 60권 대조): RapidOCR 은 부호 옆 띄어쓰기를 거의 읽지 못해
'말했다."가진 자원이'·'보세요."드디어'·'될 수있다'·'박사님의<신뢰>'·'(HMR)시장' 이 그대로 남았다(1만여 곳).
R-17(spacing)은 한글이 5자↑ 붙은 덩어리만 보므로 부호로 끊긴 자리를 못 본다.

안전장치:
  - 띄어쓰기만 바꾼다 — 글자도 부호도 바꾸지 않는다. 붙이는 것은 줄 끝에서 갈린 겹친 조사('이르기까지 의')뿐.
  - 따옴표는 한 문단(줄) 안에서 열고 닫음이 모두 맞아떨어질 때만. 하나라도 어긋나면(OCR 이 놓침) 그 줄은 그대로.
  - 닫는 부호 뒤는 Kiwi 로 조사·어미·접미사를 가려 그 뒤에서만 띄운다('"라고 말했다').
  - 제목 줄·표·쪽 표지·주석 줄은 건드리지 않는다.
"""
from __future__ import annotations

import re
from functools import lru_cache

from core import spacing

_L_FINAL = "".join(chr(c) for c in range(0xAC00, 0xD7A4) if (c - 0xAC00) % 28 == 8)
# '할 수있다'·'잃을 수도있다'. '실수없이'·'별수없이' 는 한 낱말
_SU_RE = re.compile(rf"([{_L_FINAL}]) 수(도|는|가|밖에|조차)?(?=[있없])"
                    rf"|((?![실별])[{_L_FINAL}])수(도|는|가|밖에|조차)(?=[있없])")
# 줄 끝에서 갈린 겹친 조사 — '에서·에게·까지' 뒤에 홀로 선 '는·의·를' 은 낱말일 수 없다
_JOSA_GAP_RE = re.compile(r"(?<=[가-힣])(에서|에게|으로|까지|부터) (는|의)(?= )")
_SKIP_LINE = re.compile(r"\s*(?:#|\||<!--|\[p\.\d+\]|</?t)")
_HANGUL = re.compile(r"[가-힣]")
_HANGUL_RUN = re.compile(r"[가-힣]+")
_TAIL_RUN = re.compile(r"[가-힣]+$")
_SENT_END = ".?!…"
_ATTACH = ("J", "E", "XS", "VCP")      # 조사·어미·접미사·서술격 — 앞말에 붙여 쓴다


def _fix_su(line: str) -> str:
    return _SU_RE.sub(lambda m: f"{m.group(1) or m.group(3)} 수{m.group(2) or m.group(4) or ''} ", line)


@lru_cache(maxsize=20000)
def _attached_len(stem: str, rest: str) -> int | None:
    """stem(부호 앞 말 끝) 바로 뒤 rest 에서 앞말에 붙는 글자 수. 낱말 한가운데면 None."""
    with spacing._lock:
        toks = spacing._get().tokenize(stem + rest)
    n = len(stem)
    for t in toks:
        if t.start + t.len <= n:
            continue
        if t.tag.startswith(_ATTACH):
            continue
        return t.start - n if t.start >= n else None
    return len(rest)


def _after_close(before: str, after: str, sentence_end: bool, bracket: bool) -> int:
    """닫는 부호 뒤 after 에서 띄어쓰기를 넣을 자리(글자 수). 넣지 않으면 -1."""
    m = _HANGUL_RUN.match(after)
    if not m:
        return -1
    rest = m.group()
    tail = _TAIL_RUN.search(before)
    # 문장 부호로 끝난 인용문은 앞말 꼴을 쓸 수 없다 — 인용 조사가 붙는 자리로만 본다
    stem = tail.group()[-6:] if tail else "말"
    k = _attached_len(stem, rest)
    if k is None or k >= len(rest):
        return -1
    if sentence_end and k == 1 and rest[0] == "나":      # '"뭐죠?"나보고' — 조사가 아니라 대명사
        return 0
    if k == 0:
        if _attached_len("말", rest):        # 앞말에 따라 조사로도 읽히면 그대로
            return -1
        return 0 if (sentence_end or (bracket and (len(rest) >= 2 or rest == "등"))) else -1
    return k


def _quote_marks(line: str, opens: str, closes: str, straight: str) -> list[tuple[int, bool]] | None:
    """[(자리, 여는 것인가)]. 열고 닫음이 어긋나거나 띄어쓰기 모양과 다르면 None."""
    marks, is_open = [], False
    for i, ch in enumerate(line):
        if ch not in opens + closes + straight:
            continue
        prev, nxt = line[i - 1:i], line[i + 1:i + 2]
        if ch in straight + closes and prev.isascii() and prev.isalnum() and nxt.isascii() and nxt.isalnum():
            continue                        # don't
        if ch in straight and prev.isdigit() and not is_open:
            return None                     # 24" · 5' — 단위 기호
        opening = not is_open if ch in straight else ch in opens
        if opening == is_open:
            return None
        if opening and (not nxt or nxt.isspace()):
            return None
        if not opening and prev.isspace():
            return None
        is_open = opening
        marks.append((i, opening))
    return None if is_open else marks


def _quote_inserts(line: str) -> set[int]:
    out: set[int] = set()
    for opens, closes, straight in (("“", "”", '"'), ("‘", "’", "'")):
        for i, opening in _quote_marks(line, opens, closes, straight) or []:
            if opening:
                prev = line[i - 1:i]
                if prev and (_HANGUL.match(prev) or prev in _SENT_END + ",)"):
                    out.add(i)
            else:
                body = line[:i]
                k = _after_close(body.rstrip(_SENT_END + ","), line[i + 1:], body[-1:] in _SENT_END, False)
                if k >= 0:
                    out.add(i + 1 + k)
    return out


_TITLE_RE = re.compile(r"<([^<>\n]{1,60})>|〈([^〈〉\n]{1,60})〉|《([^《》\n]{1,60})》|「([^「」\n]{1,60})」|『([^『』\n]{1,60})』")
_PAREN_RE = re.compile(r"\(([^()\n]{2,60})\)")
_HANJA_ONLY = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\s·,]+")


def _bracket_inserts(line: str) -> set[int]:
    out: set[int] = set()
    for m in _TITLE_RE.finditer(line):
        if not re.search(r"[가-힣A-Za-z]", m.group()) or m.group(1, 2, 3, 4, 5) == (None,) * 5:
            continue
        if _HANGUL.match(line[m.start() - 1:m.start()]):
            out.add(m.start())
        k = _after_close(m.group()[1:-1], line[m.end():], False, True)
        if k >= 0:
            out.add(m.end() + k)
    for m in _PAREN_RE.finditer(line):
        if re.search(r"(?<![가-힣])[가-힣]$", line[:m.start()]):
            continue                        # '비(non)대면'·'이(Lee)박사' — 한 글자 접두사·성씨 병기
        hanja = bool(_HANJA_ONLY.fullmatch(m.group(1)))
        k = _after_close(line[:m.start()], line[m.end():], False, not hanja)
        if k >= 0:
            out.add(m.end() + k)
    return out


def fix_punct_spacing(text: str) -> tuple[str, int]:
    """(본문, 고친 띄어쓰기 수). Kiwi 가 없으면 '수 있다' 만 고친다."""
    kiwi = spacing.is_available()
    lines, n = text.split("\n"), 0
    for i, line in enumerate(lines):
        if not line or _SKIP_LINE.match(line) or not _HANGUL.search(line):
            continue
        line, joined = _JOSA_GAP_RE.subn(r"\1\2", line)
        n += joined
        new = _fix_su(line)
        if kiwi:
            at = _quote_inserts(new) | _bracket_inserts(new)
            for p in sorted(at, reverse=True):
                if 0 < p < len(new) and not new[p - 1].isspace() and not new[p].isspace():
                    new = new[:p] + " " + new[p:]
        n += len(new) - len(line)
        lines[i] = new
    return "\n".join(lines), n
