"""쪽 경계 표지 [p.N] — 정제본에 원본 PDF 쪽번호를 되살린다(intent 2026-10-24 NotebookLM용 MD 구조개선).

정제(줄 잇기·문단 합치기·잡음 제거)는 쪽 경계를 이어 붙여 쪽 정보를 잃는다. 정제 과정에 표지를 실어 보내는 대신,
끝난 정제본을 쪽별 원문과 글자(한글·영숫자)로 대조해 쪽이 시작하는 자리를 찾는다(글이 책에 한 번만 나오는 쪽을 기둥으로 먼저 세우고, 나머지는 그 사이에서) — 정제 엔진(규칙·Ollama·Gemini)과
무관하다. 표지는 문장을 끊지 않게 그 문장이 끝난 뒤 줄에 두고, 장 제목·Markdown 표 안에는 넣지 않는다. 쪽이 제목으로 시작하면 그 제목 앞에 둔다.
정제가 지운 쪽(표지·광고)은 찾지 못하므로 건너뛴다. 실측: 5권 쪽의 96~98% 위치 확인(intent §10).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_KEEP_RE = re.compile(r'[0-9A-Za-z가-힣]')
_ANCHOR = 24          # 쪽 앞에서 잡는 글자 수
_ANCHOR_MIN = 12      # 이보다 글자가 적은 쪽(장 표제지 한 줄 등)은 대조하지 않는다
_ANCHOR_STEP = 20     # 첫 줄이 머리글·잡음으로 지워졌을 수 있어 이만큼씩 뒤로 옮겨 다시 잡는다
_ANCHOR_SPAN = 200
_SLACK = 2000
_SENT_END_RE = re.compile(r'[.!?…。！？]["”’\'」』)\]》]*')
_NOTE_RE = re.compile(r'(?m)<!-- /?(?:표|도식) p\d+-\d+ -->|^\|.*$')      # 표·도식을 채울 자리(object_place)와 표 줄
_TOKEN_RE = re.compile(r'(?m)⟨[^⟩\n]*⟩|^\|.*$')                       # 쪽 원문의 표 자리 표지 ⟨TABLE:쪽-번호⟩
_HEADING_RE = re.compile(r'^#{1,6} \S')


def mark_pages(text: str, pages: list[tuple[int, str]]) -> tuple[str, dict]:
    """pages: [(PDF 쪽번호, 그 쪽 원문)] 쪽 순서대로. → (표지 넣은 글, {found, missing})."""
    notes = [m.span() for m in _NOTE_RE.finditer(text)]        # 표 칸·표 자리 표지는 쪽 원문에 없거나 따로 있다
    off = {i for a, b in notes for i in range(a, b)}
    idx = [i for i, c in enumerate(text) if i not in off and _KEEP_RE.match(c)]
    cn = "".join(text[i].lower() for i in idx)        # 제목은 대소문자를 달리 적는다(원문 FINDING YOUR FOCUS)
    todo = [(no, t) for no, page in pages if len(t := "".join(_KEEP_RE.findall(_TOKEN_RE.sub("", page.lower())))) >= _ANCHOR_MIN]
    posts = _posts(cn, [t for _, t in todo])
    pos, span, found, missing = 0, 0, 0, []
    marks: list[tuple[int, int]] = []          # (넣을 자리, 쪽번호) — 자리 오름차순
    for i, (no, t) in enumerate(todo):
        hit = posts.get(i)
        if hit is None or hit < pos:
            ahead = min((p for k, p in posts.items() if k > i and p >= pos), default=len(cn))
            hit = _find(cn, t, pos, min(ahead, pos + _reach(span)))
        span += len(t)              # 못 찾은 쪽만큼 다음 쪽을 더 멀리까지 찾는다
        if hit is None:
            missing.append(no)
            continue
        found += 1
        span = len(t)
        pos = hit + 1
        at = _insert_at(text, idx[hit], no, t)
        if at is None:
            continue
        while marks and at <= marks[-1][0]:     # 같은 문장 뒤로 모이면 뒤 쪽이 이긴다
            marks.pop()
        marks.append((at, no))
    out = text
    for at, no in reversed(marks):
        if at < len(out) and out[at] != "\n" and (at == 0 or out[at - 1] == "\n"):
            out = out[:at] + f"[p.{no}]\n" + out[at:]                 # 줄 머리
        else:                                                            # 문장 뒤 — 띄어쓰기를 줄바꿈으로
            rest = out[at:].lstrip(" \t")
            out = out[:at] + f"\n[p.{no}]" + ("\n" + rest if rest and rest[0] != "\n" else rest)
    return out, {"found": found, "missing": missing}


def _reach(span: int) -> int:
    """앞 쪽이 시작한 뒤 원문 span 자가 지났으면 다음 쪽은 이 안에 있다 — 정제는 글을 줄일 뿐 늘리지 않는다(표를 끼운 몫만 여유).
    차례 쪽이 한참 뒤 본문 제목과 맞아 156쪽 책의 98쪽이 표지를 잃었다(2026-12-27)."""
    return int(span * 1.5) + _SLACK


def _posts(cn: str, texts: list[str]) -> dict[int, int]:
    """{몇째 쪽: 자리} — 첫머리 글이 정제본에 꼭 한 번 나오고, 쪽 순서와 자리 순서가 함께 가는 쪽들. 나머지는 이 사이에서만 찾는다."""
    spots, before = [], 0
    for n, t in enumerate(texts):
        hits = []
        for off in range(0, min(len(t) - _ANCHOR, _ANCHOR_SPAN) + 1, _ANCHOR_STEP):
            key = t[off:off + _ANCHOR]
            if len(set(key)) >= 6 and (i := cn.find(key)) >= 0 and cn.find(key, i + 1) < 0:
                hits.append((i, off))
        where = [i - off for i, off in hits]
        if hits and max(where) - min(where) <= _ANCHOR_SPAN and hits[0][0] <= _reach(before):     # 조각마다 딴 곳을 가리키면 머리글·되풀이 글이다
            spots.append((n, _start(cn, t, *hits[0]), before))
        before += len(t)
    best: list[tuple] = []          # 가장 긴 오름차순: (길이, 앞 자리)
    for k, (_, p, _) in enumerate(spots):
        j = max((j for j in range(k) if spots[j][1] < p), key=lambda j: best[j][0], default=None)
        best.append((best[j][0] + 1 if j is not None else 1, j))
    chain, k = [], max(range(len(best)), key=lambda k: best[k][0], default=None)
    while k is not None:
        chain.append(spots[k])
        k = best[k][1]
    out, last = {}, (0, 0)
    for n, p, before in reversed(chain):
        if p - last[0] <= _reach(before - last[1]):
            out[n], last = p, (p, before)
    return out


def _start(cn: str, t: str, i: int, off: int) -> int:
    """t[off:] 가 i 에서 맞았을 때 쪽이 시작하는 자리. 앞의 off 자 가운데 정제가 지운 머리글만큼은 앞 쪽 끝으로 넘어가지 않는다."""
    while off and i and t[off - 1] == cn[i - 1]:      # 맞은 조각 바로 앞에 이어진 글
        off, i = off - 1, i - 1
    lo = max(0, i - off - 12)
    return next((lo + m.b for m in SequenceMatcher(None, t[:off], cn[lo:i], autojunk=False).get_matching_blocks()
                 if m.size >= 6 and abs((i - lo - m.b) - (off - m.a)) <= 12), i)        # 떨어진 거리까지 같아야 우연이 아니다


def _find(cn: str, t: str, pos: int, end: int) -> int | None:
    """정제본 대조 글자열 cn[pos:end] 에서 쪽 글자 t 가 시작하는 자리."""
    k = min(_ANCHOR, len(t))
    hits = [(i, off) for off in range(0, min(len(t) - k, _ANCHOR_SPAN) + 1, _ANCHOR_STEP) if (i := cn.find(t[off:off + k], pos, end)) >= 0]
    if hits:        # 되풀이되는 안내문('3단계 패턴 훈련…')보다 이 안에 한 번만 나오는 글을 믿는다
        i, off = next(((i, o) for i, o in hits if cn.find(t[o:o + k], i + 1, end) < 0), hits[0])
        return max(pos, _start(cn, t, i, off))
    # 띄어쓰기·오타 교정으로 글자가 조금 바뀐 쪽 — 가장 길게 겹치는 곳
    win = cn[pos:end]
    m = SequenceMatcher(None, win, t[:k], autojunk=False).find_longest_match(0, len(win), 0, k)
    return pos + max(0, m.a - m.b) if m.size >= _ANCHOR_MIN else None


def _insert_at(text: str, o: int, no: int, t: str) -> int | None:
    """쪽이 o 에서 시작할 때 표지를 넣을 자리. 줄 머리면 그 줄 앞(표·빈 줄은 건너 다음 줄), 줄 중간이면 그 문장이
    끝난 자리(없으면 줄 끝). 이 쪽의 제목·표 자리가 바로 앞에 있으면 그 앞. 넣을 글이 뒤에 없으면 None."""
    ls = text.rfind("\n", 0, o) + 1
    if text[ls:].startswith("|"):
        return _next_line(text, ls)
    if not text[ls:o].strip("# \t"):
        return _own_head(text, ls, no, t)
    le = text.find("\n", o)
    le = len(text) if le < 0 else le
    if _HEADING_RE.match(text[ls:le]):     # 제목 줄은 끊지 않는다 — 제목 속 '?' 는 문장 끝이 아니다(StrategicalThinking)
        return _own_head(text, ls, no, t) if _is_own(text[ls:le], t) else _next_line(text, le + 1)
    m = _SENT_END_RE.search(text, o, le)
    while m and m.end() < le and not text[m.end()].isspace():    # '3.5'·'U.S.' 같은 문장 속 마침표
        m = _SENT_END_RE.search(text, m.end(), le)
    end = m.end() if m else le
    if not text[end:].strip():
        return None
    return end if end < le else _next_line(text, le + 1)


def _is_own(line: str, t: str) -> bool:
    """이 쪽 첫머리에 있는 제목인가 — 차례가 글자를 고쳐 적었을 수 있어 절반 넘게 같으면 된다. 제목 뒷부분만 있으면 앞 쪽에서 넘어온 제목."""
    k = "".join(_KEEP_RE.findall(line.lower()))
    same = [m for m in SequenceMatcher(None, k, t[:len(k) * 2 + 20], autojunk=False).get_matching_blocks() if m.size >= 2]
    return len(k) >= 3 and bool(same) and same[0].a <= max(2, len(k) // 6) and sum(m.size for m in same) > len(k) / 2


def _own_head(text: str, ls: int, no: int, t: str) -> int:
    """줄 머리 ls 바로 앞에 이어진 이 쪽의 제목·표 자리 표지가 있으면 그 맨 앞."""
    at, k = ls, ls
    while k > 0:
        p = text.rfind("\n", 0, k - 1) + 1
        line = text[p:k].strip()
        if line.startswith("<!-- /") and f" p{no}-" in line:       # 이 쪽의 표 — 여는 표지까지 한 덩이
            p = text.rfind(line.replace("/", "", 1), 0, p)
            if p < 0:
                break
        elif line and not (_HEADING_RE.match(line) and _is_own(line, t)):
            break
        k = p
        if line:
            at = p
    return at


def _next_line(text: str, ls: int) -> int | None:
    while ls < len(text):
        le = text.find("\n", ls)
        le = len(text) if le < 0 else le
        line = text[ls:le]
        if line.strip() and not line.startswith(("|", "<!-- /")):
            return ls
        ls = le + 1
    return None
