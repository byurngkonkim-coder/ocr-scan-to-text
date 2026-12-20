"""받은 쪽 글에서 표·도식만 떼어 결과 글의 제자리에 식별자와 함께 넣는다(2026-12-20 사용자 요청).

쪽 구간을 통째로 바꾸던 방식은 쪽 표지가 어긋난 곳(8%)에서 옆 쪽 본문을 지웠다(251권 중 66권, 41만 자).
여기서는 본문을 건드리지 않는다 — 표·도식 바로 위아래 줄을 결과 글에서 찾아 그 사이에 넣고, 그 자리에 있던
같은 표·도식의 깨진 판독 줄만 지운다. 자리를 확신할 수 없으면 넣지 않고 사유를 돌려준다.
"""
from __future__ import annotations

import bisect
import re
from collections import Counter

_KEEP_RE = re.compile(r"[0-9A-Za-z가-힣]")
_MARK_RE = re.compile(r"^\[p\.(\d+)\]$", re.M)
_CAP_RE = re.compile(r"[\s#*]*[\[<〈《(【]?\s*(?:그림|표|도표|도식|Figure|Fig|Table)\.?\s*\d", re.I)
_KEY = 10           # 자리 찾기에 쓰는 글자 수
_GAP = 40           # 위아래 줄 사이에 남의 글이 이만큼까지는 있어도 같은 자리로 본다
EMPTY_RE = re.compile(r"<!-- ((?:표|도식) p\d+-\d+) -->\s*<!-- /\1 -->")
_OPEN, _CLOSE = "[<〈《(【「『 ", "]>〉》)】」』.,"


def norm(s: str) -> str:
    return "".join(_KEEP_RE.findall(s))


def _share(a: str, b: str, n: int = 2) -> float:
    """a 의 n 글자 묶음이 b 에 든 몫"""
    grams = [a[i:i + n] for i in range(len(a) - n + 1)] or [a]
    return sum(g in b for g in grams) / len(grams)


def _depth(lines: list[str]) -> int:
    low = "\n".join(lines).lower()
    return low.count("<table") - low.count("</table>")


def mark(name: str, md: str) -> str:
    """식별자로 감싼 표·도식 — 다음에는 글을 찾지 않고 이 사이만 바꾼다."""
    return f"<!-- {name} -->\n\n{md}\n\n<!-- /{name} -->"


def empty(name: str) -> str:
    """OCR 때 남기는 빈 식별자 — 보강이 이 사이를 채운다."""
    return f"<!-- {name} -->\n<!-- /{name} -->"


def drop_empty(text: str) -> str:
    """채우지 않은 식별자를 뺀 글(TXT 짝·보낼 '읽은 글자')."""
    return re.sub(r"(?:^|\n)[ \t]*" + EMPTY_RE.pattern + r"[ \t]*(?=\n|$)", "", text)


def items(page_md: str) -> list[dict]:
    """받은 쪽 글 → 표·도식 묶음 [{kind, md, up, dn}]. up·dn 은 가까운 줄부터. 사이에 글이 없는 표·도식은 한 묶음이다."""
    lines, parts, i = page_md.split("\n"), [], 0          # parts: (종류 또는 "", 줄들)
    while i < len(lines):
        s, j = lines[i].strip(), i + 1
        kind = ""
        if s.startswith("|") and s.count("|") > 1:
            kind = "표"
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            full = [l for l in lines[i:j] if norm(l)]
            form = j - i > 2 and any(len(norm(c)) > 1 for l in full for c in l.split("|"))    # 제목 줄 아래가 빈 서식
            if len(full) < 2 and not form:      # 한 줄뿐인 것은 장식 글자('공|병|호')·표지 문구다
                kind = ""
        elif s.lower().startswith("<table"):
            kind = "표"
            while j < len(lines) and _depth(lines[i:j]) > 0:      # 표 안에 표가 들기도 한다(무역 서식)
                j += 1
        elif s == "[도식]":
            kind = "도식"
            end = next((k for k in range(j, len(lines)) if lines[k].strip() == "[도식]" or lines[k].startswith("#")), len(lines))
            link = next((k for k in range(j, end) if lines[k].strip() == "[연결]"), None)
            start = link + 2 if link is not None else next((k for k in range(j, end) if lines[k].strip()), j)
            j = next((k for k in range(start, end) if not lines[k].strip()), end)
        parts.append((kind, lines[i:j]))
        i = j
    out = []
    for k, (kind, block) in enumerate(parts):
        if not kind:
            continue
        before = next((b for b in reversed(parts[:k]) if b[0] or norm("".join(b[1]))), None)
        if out and before and before[0]:                  # 바로 앞이 표·도식
            out[-1]["md"] += "\n\n" + "\n".join(block)
            out[-1]["end"] = k
            continue
        out.append({"kind": kind, "md": "\n".join(block), "at": k, "end": k})
    for o in out:
        o["up"] = [l for q, b in reversed(parts[:o.pop("at")]) if not q for l in b if norm(l)]
        o["dn"] = [l for q, b in parts[o.pop("end") + 1:] if not q for l in b if norm(l)]
    return out


def _find(cn: str, rows: list[str], lo: int, hi: int, end: bool) -> tuple[int | None, int]:
    """가까운 줄부터 cn[lo:hi] 에 한 번만 나오는 열쇠를 찾는다 → (줄이 끝난 자리·시작한 자리, 사이에 못 찾고 남은 줄 수).
    그보다 가까운 짧은 줄은 이어서 나오면 지나간다 — 안 그러면 문장 끝 한 줄('에 한정한다')이 표 아래로 간다."""
    for k, row in enumerate(rows[:4]):
        t = norm(row)
        for off in (0, 3, 6, 10):
            key = t[max(0, len(t) - _KEY - off):len(t) - off] if end else t[off:off + _KEY]
            if len(key) < 6:
                break
            i = cn.find(key, lo, hi)
            if i < 0 or cn.find(key, i + 1, hi) >= 0:
                continue
            p = i + len(key) + off if end else i - off
            left = k
            for near in reversed(rows[:k]):
                n = norm(near)
                if end and cn.startswith(n, p):
                    p += len(n)
                elif not end and cn.endswith(n, 0, p):
                    p -= len(n)
                else:
                    break
                left -= 1
            return max(lo, min(p, hi)), left
    return None, 0


def _own(line: str, obj: str) -> bool:
    n = norm(line)
    if len(n) >= 25 and _share(n, obj, 4) < .5:      # 긴 본문 줄은 두 글자 묶음이 큰 표와 우연히 맞는다 — 본문을 지우지 않게
        return False
    return n in obj or (len(n) > 2 and _share(n, obj) >= (.5 if line.lstrip().startswith("|") else .7))


def _adjacent(text: str, p: int, obj: str, back: bool) -> list[tuple[int, int]]:
    """p 에 맞닿은, 같은 표·도식의 깨진 판독 줄 [(시작, 끝)]. 빈 줄과 쪽 표지는 지나간다."""
    got, spans = [], []
    while (p > 0) if back else (p < len(text)):
        if back:
            s, e = text.rfind("\n", 0, p - 1) + 1, p
        else:
            s, e = p, (text.find("\n", p) + 1 or len(text))
        line = text[s:e].strip()
        if not _MARK_RE.fullmatch(line) and norm(line):
            if line.startswith("#") or not _own(line, obj):
                break
            spans, got = got + [(s, e)], got + [(s, e)]
        elif line.startswith("|") and not _MARK_RE.fullmatch(line):
            got = got + [(s, e)]
        p = s if back else e
    return spans if not got else got


def _fill(text: str, a: int, b: int, block: str, md: str) -> str:
    """빈 식별자 text[a:b] 를 block 으로 채우고, 맞닿은 같은 표·도식의 깨진 판독 줄을 지운다."""
    obj = norm(re.sub(r"<[^>]+>", " ", md))
    start, end = text.rfind("\n", 0, a) + 1, text.find("\n", b) + 1 or len(text)
    gone = sorted(_adjacent(text, start, obj, True) + _adjacent(text, end, obj, False))
    return (_without(text, 0, start, gone).rstrip() + "\n\n" + block + "\n\n"
            + _without(text, end, len(text), gone).lstrip("\n")).lstrip("\n")


def _run(text: str, s: int, e: int, obj: str) -> list[tuple[int, int]]:
    """text[s:e] 에서 이 표·도식의 깨진 판독 줄이 이어진 곳 — 글자의 절반이 모여 있을 때만. 쪽 전체가 표라
    위아래 글이 없는 쪽(찾아보기·서식)의 자리다."""
    runs, cur, p = [], [], s
    for line in text[s:e].splitlines(keepends=True):
        row = line.strip()
        if norm(row) and not _MARK_RE.fullmatch(row):
            if not row.startswith("#") and _own(row, obj):
                cur.append((p, p + len(line)))
            else:
                runs, cur = runs + [cur], []
        p += len(line)
    size = lambda run: sum(len(norm(text[a:b])) for a, b in run)
    best = max(runs + [cur], key=size)
    return best if size(best) >= max(20, .5 * len(obj)) else []


def _crosses(e: tuple, fixed: list[tuple]) -> bool:
    return any((e[0] - p) * (1 if e[1] > key else -1) < 0 for p, key in fixed)


def _out_of_order(edits: list[tuple]) -> list[tuple]:
    """책 차례와 어긋난 자리들 — 차례를 지키는 가장 많은 것만 남기고 나머지를 돌려준다."""
    seq = sorted(edits, key=lambda e: e[1])
    best = [(1, None)] * len(seq)
    for i in range(len(seq)):
        for j in range(i):
            if seq[j][0] <= seq[i][0] and best[j][0] + 1 > best[i][0]:
                best[i] = (best[j][0] + 1, j)
    keep, i = set(), max(range(len(seq)), key=lambda n: best[n][0], default=None)
    while i is not None:
        keep.add(i)
        i = best[i][1]
    return [e for i, e in enumerate(seq) if i not in keep]


def put(text: str, pages: dict[int, str], finish=lambda md, no: md) -> tuple[str, dict]:
    """pages: {쪽: 받은 글} → (새 글, {done: [식별자], held: {식별자: 사유}}). finish(글, 쪽) 은 넣을 모양으로 다듬는 함수."""
    done, held = [], {}
    for no in sorted(pages):                    # 식별자가 이미 있는 자리 — 비어 있으면 채우고, 들어 있으면(사람이 고쳤을 수 있다) 둔다
        got = [(f"{o['kind']} p{no}-{k}", o) for k, o in enumerate(items(pages[no]), 1)]
        same = set(re.findall(rf"<!-- ((?:표|도식) p{no}-\d+) -->", text)) == {n for n, _ in got}
        for name, o in got:
            a, b = text.find(f"<!-- {name} -->"), text.find(f"<!-- /{name} -->")
            if not 0 <= a < b:
                continue
            if norm(text[a + len(f"<!-- {name} -->"):b]):
                done.append(name)
            elif same:
                text = _fill(text, a, b + len(f"<!-- /{name} -->"), mark(name, finish(o["md"], no)), o["md"])
                done.append(name)
        if got and not same:    # 감지한 상자와 받은 표·도식의 수가 다르면 번호가 밀릴 수 있다 — 빈 식별자를 걷고 위아래 글로 찾는다
            text = re.sub(rf"\s*<!-- ((?:표|도식) p{no}-\d+) -->\s*<!-- /\1 -->\s*", "\n\n", text)
    had = set(done)
    fixed = [(text.find(f"<!-- {n} -->"), tuple(map(int, re.search(r"p(\d+)-(\d+)$", n).groups()))) for n in done]
    sign = [False] * len(text)                  # 쪽 표지의 글자는 자리 찾기에 쓰지 않는다
    for m in _MARK_RE.finditer(text):
        sign[m.start():m.end()] = [True] * (m.end() - m.start())
    idx = [i for i, c in enumerate(text) if not sign[i] and _KEEP_RE.match(c)]
    cn = "".join(text[i] for i in idx)
    marks = [(int(m.group(1)), bisect.bisect_left(idx, m.start())) for m in _MARK_RE.finditer(text)]
    # 받은 글 세 쪽 넘게 첫머리·끝에 되풀이되는 줄(머리글·바닥글·저작권 표시)은 제 쪽 안에서만 자리 기준으로 쓴다
    edge = Counter()
    for md in pages.values():
        rows = [n for n in map(norm, md.splitlines()) if n]
        edge.update({n for n in rows[:2] + rows[-2:] if len(n) >= 6})
    anchors = lambda rows: [l for l in rows if edge[norm(l)] < 3]
    edits = []          # (넣을 자리, (쪽, 번호), 글, 지울 줄들)
    late = []           # 위아래 글로 자리를 못 정한 것 — 정한 것들 사이에서 판독 줄이 뭉친 곳을 찾는다
    for no in sorted(pages):
        lo = ([0, 0] + [p for n, p in marks if n < no])[-2]
        hi = ([p for n, p in marks if n > no] + [len(cn)] * 2)[1]
        mine = next(((p, q) for (n, p), (_, q) in zip(marks, marks[1:] + [(0, len(cn))]) if n == no), None)
        for k, o in enumerate(items(pages[no]), 1):
            name = f"{o['kind']} p{no}-{k}"
            if name in had:
                continue
            obj = norm(re.sub(r"<[^>]+>", " ", o["md"]))
            rows = o["up"], o["dn"]
            o["up"], o["dn"] = map(anchors, rows)
            a, ka = _find(cn, o["up"], lo, hi, True)
            b, kb = _find(cn, o["dn"], lo, hi, False)
            if a is None and mine:
                p, q = _find(cn, rows[0], *mine, True)
                if p is not None and (b is None or p <= b):       # 아랫글보다 뒤면 틀린 기준이다
                    a, ka, o["up"] = p, q, rows[0]
            if b is None and mine:
                p, q = _find(cn, rows[1], *mine, False)
                if p is not None and (a is None or a <= p):
                    b, kb, o["dn"] = p, q, rows[1]
            cap_up = a is not None and ka == 0 and bool(_CAP_RE.match(o["up"][0]))
            cap_dn = b is not None and kb == 0 and bool(_CAP_RE.match(o["dn"][0]))
            after = idx[a - 1] + 1 if a else 0                         # 윗줄 바로 뒤
            while after < len(text) and text[after] in _CLOSE and not sign[after]:
                after += 1
            before = idx[b] if b is not None and b < len(idx) else len(text)     # 아랫줄 바로 앞
            while before and text[before - 1] in _OPEN and not sign[before - 1]:
                before -= 1
            before = text.rfind("\n", 0, before) + 1 if not text[text.rfind("\n", 0, before) + 1:before].strip("#* -·•") else before
            at, cut = None, []
            if a is not None and b is not None and a <= b:
                gap = cn[a:b]
                if len(gap) <= _GAP or _share(gap, obj) >= .5:
                    at = after
                    s = after
                    for line in text[after:before].splitlines(keepends=True):
                        if not _MARK_RE.fullmatch(line.strip()) and (norm(line) or line.strip().startswith("|")) and _own(line, obj) \
                                and not line.startswith("#"):
                            cut.append((s, s + len(line)))
                        s += len(line)
            if at is None and cap_up:
                at, cut = after, _adjacent(text, text.find("\n", after) + 1 or len(text), obj, False)
            elif at is None and cap_dn:
                at, cut = before, _adjacent(text, before, obj, True)
            elif at is None and (a is None) != (b is None):            # 한쪽만 — 맞닿은 줄을 찾았거나 옆이 같은 표·도식일 때만 믿는다
                start = (text.find("\n", after) + 1 or len(text)) if b is None else before
                near = _adjacent(text, start, obj, a is None)
                if (ka if b is None else kb) == 0 or sum(len(norm(text[s:e])) for s, e in near) >= max(4, .3 * len(obj)):
                    at, cut = after if b is None else before, near
            if at is None:
                late.append((no, k, name, o, obj, lo, hi, "위아래 글을 찾지 못함" if a is None and b is None else
                             "한쪽 글만 찾음" if a is None or b is None else
                             "위아래 글의 순서가 다름" if a > b else "위아래 글 사이에 다른 글이 있음"))
                continue
            edits.append((at, (no, k), mark(name, finish(o["md"], no)), cut))
            done.append(name)
    # 책의 차례를 거스르는 자리는 믿지 않는다 — 이어진 쪽에 닮은 표가 있으면 뒤 쪽 표가 앞 쪽 표 자리로 갔다
    for e in _out_of_order([e for e in edits if not _crosses(e, fixed)]) + [e for e in edits if _crosses(e, fixed)]:
        edits.remove(e)
        name = e[2].split("<!-- ", 1)[1].split(" -->", 1)[0]
        done.remove(name)
        held[name] = "앞뒤 표·도식과 순서가 뒤바뀜"
    for no, k, name, o, obj, lo, hi, why in late:
        s = max([e[0] for e in edits + fixed if e[1] < (no, k)], default=0)
        e = min([e[0] for e in edits + fixed if e[1] > (no, k)], default=len(text))
        own = next((m for m in _MARK_RE.finditer(text) if int(m.group(1)) == no), None)
        spot = lambda n: idx[n] if n < len(idx) else len(text)
        areas = [(text.rfind("\n", 0, spot(lo)) + 1, spot(hi))] if idx else []
        if own:                                 # 제 쪽 구간을 먼저, 없으면 표지가 어긋났을 때를 보아 옆 구간까지
            nxt = _MARK_RE.search(text, own.end())
            areas.insert(0, (own.end(), nxt.start() if nxt else len(text)))
        used = {c for x in edits for c in x[3]}
        cut = next((c for p, q in areas if max(p, s) < min(q, e)
                    and (c := _run(text, max(p, s), min(q, e), obj)) and not used & set(c)), [])
        if cut:
            edits.append((cut[0][0], (no, k), mark(name, finish(o["md"], no)), cut))
            done.append(name)
        else:
            held[name] = why
    gone = sorted({c for *_, cut in edits for c in cut})
    out, p = [], 0
    for at, _, block, _ in sorted(edits):
        out.append(_without(text, p, at, gone).rstrip() + "\n\n" + block + "\n\n")
        p = at
    out.append(_without(text, p, len(text), gone).lstrip(" \n") if edits else text)
    new = "".join(out)
    if edits:                                   # 깨진 표를 지운 자리에 홀로 남은 칸 나눔 줄
        new = re.sub(r"(?m)(?<!\|)(\n\n)(?:\|[ :|-]*-[ :|-]*\|[ \t]*\n\s*)+", r"\1", new)
    return new, {"done": done, "held": held}


def _without(text: str, s: int, e: int, gone: list[tuple[int, int]]) -> str:
    out = []
    for a, b in gone:
        if b <= s or a >= e or a < s:
            continue
        out.append(text[s:a])
        s = max(s, min(b, e))
    out.append(text[s:e])
    return re.sub(r"\n{3,}", "\n\n", "".join(out)) if len(out) > 1 else out[0]
