"""MD 일괄 개선 도구 — 한 권 다시 만들기: 판독 원문 → 정제 → 차례·제목·쪽 표지 맞추기 → 판정.

tools/reprocess_book.reprocess 와 같은 부품을 쓰되, 초격차에서 손으로 고친 것(2026-12-27)을 규칙으로 넣었다:
- 1차 정제가 추정으로 끼운 장 제목을 뺀 뒤 차례를 다시 맞춘다(엉뚱한 쪽의 '# 3장' 이 앞 절 제목을 모두 건너뛰게 했다).
- 인쇄 차례와 본문 순서가 다른 글(특집)은 본문 순서로 맞추고, 차례 목록은 인쇄 순서로 둔다.
- 본문에 글자가 없는 장 제목은 그 장의 첫 절 앞에 세운다. 절도 없으면 세우지 않고 '확인 필요'로 남긴다.
- 어긋난 [p.N] 표지를 판독 원문의 쪽 첫 줄 자리로 옮긴다. 빈 제목 줄·빈 표 표지를 지운다.
유료 API 를 부르지 않는다 — local_only() 가 이 프로세스의 외부 연결을 모두 막는다.
"""
from __future__ import annotations

import bisect
import re
import socket
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import md_check as mc  # noqa: E402
from md_check import MARK_RE, han, norm  # noqa: E402

DRIFT_MAX = 120        # 쪽 표지가 제자리에서 한글 이만큼 넘게 떨어지면 옮긴다
SHRINK_OK = 0.01       # 본문이 옛 MD 보다 이만큼 넘게 줄면 교체하지 않는다(제대로 만든 14권은 0.2% 안)
MOVE_SHARE = 0.15      # 본문 순서와 다른 차례 항목이 이 몫을 넘으면 차례를 잘못 읽은 것으로 보고 건드리지 않는다
LAYER_NOTE = "글자층을 그대로 씀"
_FRONT = 40            # 차례 쪽은 이 안에서만 찾는다
_HINT_RE = re.compile(r'\s*@$')
_HEADING_RE = re.compile(r'^#{1,6} \S')
_SENT_RE = re.compile(r'(?<!\d)[.!?…。]["”’\'」』)\]]*(?=\s|[가-힣"“‘\'(「『])')


class PaidCallBlocked(RuntimeError):
    pass


def local_only() -> None:
    """이 프로세스에서 이 PC 밖으로 나가는 연결을 막는다 — 설정에 API 키가 있어도 유료 판독이 될 수 없다."""
    if getattr(socket.socket, "_md_local_only", False):
        return
    real, real_ex = socket.socket.connect, socket.socket.connect_ex

    def check(addr):
        host = addr[0] if isinstance(addr, tuple) else ""
        if host and host not in ("127.0.0.1", "::1", "localhost"):
            raise PaidCallBlocked(f"외부 연결을 막음: {host}")

    def connect(self, addr):
        check(addr)
        return real(self, addr)

    def connect_ex(self, addr):
        check(addr)
        return real_ex(self, addr)
    socket.socket.connect, socket.socket.connect_ex, socket.socket._md_local_only = connect, connect_ex, True
    from core import claude_vision, gemini_vision, llm_corrector, ollama_vision

    def blocked(*_, **__):
        raise PaidCallBlocked("유료 판독·교정은 쓰지 않습니다")
    claude_vision.run = gemini_vision.run = gemini_vision.run_text = ollama_vision.run = blocked
    llm_corrector.is_available = lambda: False


# ── 쪽 글 ────────────────────────────────────────────────────────────────────

def page_text(p) -> str:
    """판독 원문 + 따로 담긴 글(인용 상자·목록은 raw_text 가 아니라 figures 에 들어간다)."""
    return "\n".join([p.raw_text or "", *(re.sub(r'(?m)^\[[^\]\n]*\]$|<!--[^\n]*?-->|^> ?', '', f) for f in p.figures)])


def toc_pages(entries: list[dict], pages) -> set[int]:
    """차례가 인쇄된 쪽 번호 — 앞부분에서 차례 제목이 서로 다르게 4개 이상 나오는 쪽."""
    keys = {k for e in entries if len(k := norm(e["title"])) >= 4}
    if not keys:
        return set()
    out: list[int] = []
    for p in pages[:min(_FRONT, max(8, len(pages) // 5))]:
        t = norm(page_text(p))
        if sum(k in t for k in keys) >= min(4, max(2, len(keys) // 2)):
            if out and p.page_num - out[-1] > 2:      # 본문의 장 여는 쪽(절 이름 목록)은 차례가 아니다
                break
            out.append(p.page_num)
    return set(out)


def _title_page(title: str, pages, skip: set[int]) -> float | None:
    """제목이 따로 선 줄(세 줄까지 이어)로 꼭 한 쪽에만 나오면 그 쪽 + 쪽 안의 줄 자리(소수). 짧은 제목은 확신할 수
    없어 찾지 않는다."""
    key = norm(re.sub(r'^\s*\d{1,2}\s*[.)]?\s+', '', title))
    if len(key) < 6:
        return None
    hits = []
    for p in pages:
        if p.page_num in skip:
            continue
        rows = [norm(l) for l in (p.raw_text or "").splitlines() if norm(l)]
        at = next((i for i in range(len(rows)) if any("".join(rows[i:i + k]) == key for k in (1, 2, 3))), None)
        if at is not None:
            hits.append(p.page_num + at / (len(rows) + 1))
    return hits.pop() if len(hits) == 1 else None


def printed_order(entries: list[dict], pages, skip: set[int]) -> list[dict]:
    """스스로 만든 차례를 차례 쪽에 인쇄된 순서로 — 정제가 쪽 모양으로 찾아 더한 소제목(R-25)이 엉뚱한 자리에 끼어
    뒤 제목을 건너뛰게 했다. 차례 쪽에 없는 항목은 본문 쪽 순서에 맞는 자리에 넣는다."""
    toc = "".join(norm(p.raw_text or "") for p in pages if p.page_num in skip)
    used: dict[str, int] = {}
    at: list[int | None] = []
    for e in entries:
        k = norm(e["title"])
        i = toc.find(k, used.get(k, 0)) if len(k) >= 3 else -1
        at.append(i if i >= 0 else None)
        used[k] = i + 1 if i >= 0 else 0
    if sum(i is not None for i in at) < max(5, len(entries) * .6):
        return entries
    out = [entries[i] for i in sorted((i for i, a in enumerate(at) if a is not None), key=at.__getitem__)]
    spot = {id(e): _title_page(e["title"], pages, skip) for e in entries}
    for i, a in enumerate(at):
        if a is None:
            e, here = entries[i], spot[id(entries[i])]
            k = (next((n for n, o in enumerate(out) if here is not None and (spot[id(o)] or 0) > here), None) if here is not None
                 else next((n + 1 for n, o in enumerate(out) if i and o is entries[i - 1]), 0))
            out.insert(len(out) if k is None else k, e)
    return out


def body_order(entries: list[dict], pages, skip: set[int]) -> tuple[list[int], list[str]]:
    """→ (차례 항목 번호를 본문에 나오는 순서로, 옮긴 제목). 인쇄 순서와 다른 쪽에 있는 항목(하위 항목 없는 것)만 옮긴다."""
    same = list(range(len(entries)))
    at = [None if (p := _title_page(e["title"], pages, skip)) is None else int(p) for e in entries]
    known = [i for i, p in enumerate(at) if p is not None]
    if len(known) < 3:
        return same, []
    tails: list[int] = []                             # 가장 긴 늘어나는 줄기 = 제 순서인 항목
    prev: dict[int, int | None] = {}
    last: list[int] = []
    for i in known:
        k = bisect.bisect_right(tails, at[i])
        prev[i] = last[k - 1] if k else None
        if k == len(tails):
            tails.append(at[i])
            last.append(i)
        else:
            tails[k], last[k] = at[i], i
    keep, i = set(), last[-1]
    while i is not None:
        keep.add(i)
        i = prev[i]
    leaf = lambda i: i + 1 == len(entries) or entries[i + 1]["level"] <= entries[i]["level"]
    moved = [i for i in known if i not in keep and leaf(i) and len(norm(entries[i]["title"])) >= 5]
    if not moved or len(moved) > max(2, len(known) * MOVE_SHARE):
        return same, []
    order = [i for i in same if i not in moved]
    for i in moved:
        k = next((n for n, j in enumerate(order) if j in keep and at[j] > at[i]), len(order))
        while k and at[order[k - 1]] is None and order[k - 1] > i:      # 쪽을 모르는 장 제목 사이에서는 인쇄 순서를 지킨다
            k -= 1
        order.insert(k, i)
    return order, [entries[i]["title"] for i in moved]


def split_joined(entries: list[dict], missing: set[str], pages, skip: set[int]) -> tuple[list[dict], int]:
    """차례 쪽 한 줄에 이어 인쇄된 제목들('리더는 조직의 뇌|리더의 유형에 따른 4R')을 나눈다 — 본문에서 못 찾은 항목
    (missing)이고, 나눈 조각이 모두 본문에 따로 선 줄로 있을 때만. 글자는 차례에서 읽은 그대로다."""
    have = {norm(e["title"]) for e in entries}
    rows = {norm(l) for p in pages if p.page_num not in skip for l in page_text(p).splitlines()}

    def cut(key: str, depth: int = 4) -> list[int] | None:
        if key in rows:
            return []
        for i in range(4, len(key) - 3) if depth > 1 else ():
            if key[:i] in rows and (rest := cut(key[i:], depth - 1)) is not None:
                return [i, *(i + r for r in rest)]
        return None
    out, n = [], 0
    for e in entries:
        title = e["title"].replace("ㅣ", "|")
        where = [i for i, c in enumerate(title) if norm(c)]
        at = cut(norm(title)) if len(where) >= 10 and norm(title) in missing else None
        if not at:
            out.append(e)
            continue
        edges = [0, *(where[i] for i in at), len(title)]
        parts = [title[a:b].strip(" |/") for a, b in zip(edges, edges[1:])]
        out += [{**e, "title": t, "page": e.get("page") if k == len(parts) - 1 else None}
                for k, t in enumerate(parts) if norm(t) not in have]      # 쪽 모양으로 이미 찾은 제목은 두 번 넣지 않는다
        n += 1
    return out, n


def drop_guessed(md: str, entries: list[dict], pages, skip: set[int]) -> tuple[str, int]:
    """본문 쪽에 글자가 없는데 정제가 끼워 넣은 장 제목 줄을 뺀다. 비슷한 줄이라도 있으면(판독 오타) 둔다."""
    from difflib import SequenceMatcher
    rows = [norm(l) for p in pages if p.page_num not in skip for l in page_text(p).splitlines()]
    rows = [r for r in rows if r]
    multi = len({e["level"] for e in entries}) > 1
    chapters = {norm(e["title"]) for e in entries if mc.is_chapter(e, multi)}
    flat = "".join(rows)

    def printed(key: str) -> bool:
        if key in flat:
            return True
        near = [r for r in rows if abs(len(r) - len(key)) <= max(2, len(key) * .4)]
        return any(SequenceMatcher(None, r, key, autojunk=False).ratio() >= .7 for r in near)
    out, dropped = [], 0
    for l in md.split("\n"):
        if _HEADING_RE.match(l) and (k := norm(l)) in chapters and not printed(k):
            dropped += 1
            continue
        out.append(l)
    return "\n".join(out), dropped


def place_confirmed(body: str, entries: list[dict], pages, skip: set[int]) -> tuple[str, int]:
    """판독 원문에서 따로 선 줄로 한 쪽에만 있는 제목인데 본문 제목으로 서지 못한 것을 세운다 — 앞뒤 제목 사이에
    그 글자가 줄 전체·줄 머리·문장 뒤 줄 끝으로 꼭 한 번 나올 때만. 글자를 더하거나 지우지 않는다."""
    n, times = 0, Counter(norm(e["title"]) for e in entries)
    for i, e in enumerate(entries):
        key = norm(e["title"])
        heads = [(m.start(), norm(m[0])) for m in re.finditer(r'(?m)^#{1,6} .*$', body)]
        at = {k: p for p, k in reversed(heads) if times[k] == 1}     # 되풀이되는 제목('격의 발견')은 앞뒤 경계로 쓰지 않는다
        if key in at or _title_page(e["title"], pages, skip) is None:
            continue
        before = [at[k] for x in entries[:i] if (k := norm(x["title"])) in at]
        after = [at[k] for x in entries[i + 1:] if (k := norm(x["title"])) in at]
        lo, hi = (body.find("\n", max(before)) + 1 if before else 0), min(after, default=len(body))
        if lo >= hi:
            continue
        idx = [k for k in range(lo, hi) if norm(body[k])]
        flat, hits, k = "".join(norm(body[k]) for k in idx), [], 0
        while (k := flat.find(key, k)) >= 0:
            a, b, k = idx[k], idx[k + len(key) - 1] + 1, k + 1
            while b < len(body) and body[b] in "?!.)’”\"'":
                b += 1
            left, right = body[body.rfind("\n", 0, a) + 1:a].strip(" “‘\"'"), body[b:].split("\n", 1)[0].strip()
            if left.startswith(("#", "|", ">", "<")) or "\n" in body[a:b].strip():
                continue
            if not left and (not right or norm(right)[:1]) or not right and left[-1:] in (".", "!", "?", "다"):
                hits.append((a, b, bool(left or right)))
        alone = [h for h in hits if not h[2]] or hits
        if len(alone) != 1:
            continue
        a, b, _ = alone[0]
        a -= len(body[:a]) - len(body[:a].rstrip(" “‘\"'"))
        body = body[:a].rstrip(" ") + f"\n\n{'#' * min(e['level'], 6)} {e['title']}\n\n" + body[b:].lstrip(" ")
        n += 1
    return re.sub(r'\n{3,}', '\n\n', body), n


def place_located(body: str, entries: list[dict], pages, skip: set[int]) -> tuple[str, list[str]]:
    """차례 순서가 지켜지는 배치로 빠진 제목을 찾아 세운다 — 제목마다 원문에서 비슷한 줄(이어진 3줄까지)을 모으고,
    앞뒤 순서가 맞는 조합 가운데 가장 많이 맞는 것을 고른다. 여러 줄로 인쇄된 제목·여러 쪽에 나오는 제목이 이렇게
    자리를 찾는다(뒤죽박죽 262개 중 255개). 제목 줄로 확인된 글자만 제목으로 바꾸고 나머지는 두지 않는다."""
    keys = [norm(e["title"]) for e in entries]
    heads = {norm(l) for l in body.split("\n") if _HEADING_RE.match(l)}
    if all(k in heads for k in keys):
        return body, []
    long = {k for k in keys if len(k) >= 4}
    lists = {p.page_num for p in pages[:_FRONT] if sum(k in norm(page_text(p)) for k in long) >= 4}   # 못 알아본 차례 쪽·장 여는 쪽
    rows = [(p.page_num, k) for p in pages if p.page_num not in skip | lists
            for l in (p.raw_text or "").split("\n") if (k := norm(l))]
    seen, two = Counter(k for _, k in rows), lambda t: {t[i:i + 2] for i in range(len(t) - 1)}
    where: dict[str, list[int]] = {}
    for i, (_, k) in enumerate(rows):
        if seen[k] < 3:                               # 쪽마다 되풀이되는 머리글은 제목 자리가 아니다
            for g in two(k):
                where.setdefault(g, []).append(i)
    states: list[tuple[int, float, tuple | None]] = [(-1, 0.0, None)]          # (끝난 줄, 점수, 고른 길) — 둘 다 오름차순
    for a, key in enumerate(keys):
        near, best = Counter(i for g in two(key) for i in where.get(g, ())) if len(key) >= 4 else Counter(), {}
        for i, _ in near.most_common(40):
            for s in (i, i - 1, i - 2):
                for w in (1, 2, 3):
                    if s < 0 or s + w > len(rows) or rows[s][0] != rows[s + w - 1][0]:
                        continue
                    t = "".join(k for _, k in rows[s:s + w])
                    if .8 <= len(t) / len(key) <= 1.25 and (r := SequenceMatcher(None, t, key, autojunk=False).ratio()) >= .85 \
                            and r > best.get(s, (0,))[0]:
                        best[s] = (r, w)
        at = [x[0] for x in states]
        new = [(s + w - 1, states[j][1] + r, (a, s, w, states[j][2])) for s, (r, w) in sorted(best.items())
               if (j := bisect.bisect_left(at, s) - 1) >= 0]
        states, top, both = [], -1.0, sorted(states + new, key=lambda x: (x[0], -x[1]))
        for x in both:
            if x[1] > top:
                states.append(x)
                top = x[1]
    spots, path = [], states[-1][2]
    while path:
        spots.append(path[:3])
        path = path[3]
    done, sure = [], {keys[a] for a, *_ in spots}     # 순서로 고른 제목만 앞뒤 경계로 — 잘못 선 제목이 자리를 가리지 않게
    for a, s, w in spots:                             # 뒤에서 앞으로
        if keys[a] in heads:
            continue
        spans = [(m.start(), norm(m[0])) for m in re.finditer(r'(?m)^#{1,6} .*$', body)]
        at = {k: p for p, k in reversed(spans) if k in sure and keys.count(k) == 1}
        before, after = [at[k] for k in keys[:a] if k in at], [at[k] for k in keys[a + 1:] if k in at]
        lo, hi = (body.find("\n", max(before)) + 1 if before else 0), min(after, default=len(body))
        idx = [k for k in range(lo, hi) if norm(body[k])]
        flat = "".join(norm(body[k]) for k in idx)
        t, follow = "".join(k for _, k in rows[s:s + w]), "".join(k for _, k in rows[s + w:s + w + 4])[:10]
        i = flat.find(t + follow)
        if i < 0 and flat.count(t) == 1:
            i = flat.find(t)
        if i < 0:
            continue
        x, y = idx[i], idx[i + len(t) - 1] + 1
        while y < len(body) and body[y] in "?!.)’”\"'":
            y += 1
        ls = body.rfind("\n", 0, x) + 1
        left, right = body[ls:x].strip(" “‘\"'"), body[y:].split("\n", 1)[0].strip()
        if body[ls:ls + 1] in ("#", "|", ">", "<", "-") or MARK_RE.search(body[x:y]) \
                or (left and left[-1:] not in (".", "!", "?", "다", "”", '"') and len(t) < 8) \
                or (len(t) < 6 and (left or right)):
            continue
        x -= len(body[:x]) - len(body[:x].rstrip(" “‘\"'"))
        body = body[:x].rstrip(" ") + f"\n\n{'#' * min(entries[a]['level'], 6)} {entries[a]['title']}\n\n" + body[y:].lstrip(" ")
        done.append(entries[a]["title"])
    return re.sub(r'\n{3,}', '\n\n', body), done[::-1]


def place_parents(body: str, entries: list[dict], printed: str | None = None) -> tuple[str, list[str], list[str]]:
    """본문에 없는 윗단계 제목을 그 아래 항목 가운데 처음 선 제목 앞에 세운다. entries 는 본문 순서.
    printed: 차례 쪽 글(스스로 만든 차례일 때). → (글, 세운 제목, 그 가운데 자리를 확신할 수 없는 제목) — 바로 다음
    항목이 본문에 없거나 차례 쪽에 없는 소제목이면 장이 더 앞에서 시작했을 수 있다."""
    unsure = []
    heads = lambda: {norm(l): i for i, l in reversed(list(enumerate(lines))) if _HEADING_RE.match(l)}
    lines, placed, times = body.split("\n"), [], Counter(norm(e["title"]) for e in entries)
    for i in range(len(entries) - 1, -1, -1):           # 아래에서 위로 — 끼운 줄이 앞 항목의 자리를 바꾸지 않게
        e, at = entries[i], heads()
        if norm(e["title"]) in at:
            continue
        kids, first = [], ""
        for k in entries[i + 1:]:
            if k["level"] <= e["level"]:
                break
            kids.append(at.get(norm(k["title"])))
            first = first if len(kids) > 1 else norm(k["title"])
        before = [at[t] for k in entries[:i] if (t := norm(k["title"])) in at and times[t] == 1]
        spot = next((k for k in kids if k is not None), None)
        if spot is None or (before and max(before) > spot):    # 앞 항목보다 앞에 서게 되면 자리를 모르는 것이다
            continue
        lines[spot:spot] = ["#" * min(e["level"], 6) + " " + e["title"], ""]
        placed.append(e["title"])
        if kids[0] is None or (printed and first[:6] not in printed):
            unsure.append(e["title"])
    return "\n".join(lines), placed[::-1], unsure[::-1]


def place_hints(md: str, hints: list[tuple[dict, int]]) -> tuple[str, list[str]]:
    """책정보 파일에 '제목 @PDF쪽' 으로 적은 항목을 그 쪽 표지 앞에 세운다(사람이 PDF 를 보고 적은 자리)."""
    placed = []
    for e, page in hints:
        head = "#" * min(e["level"], 6) + " " + e["title"]
        if any(l == head for l in md.split("\n")):
            continue
        if m := re.search(rf'^\[p\.{page}\]$', md, re.M):
            md = md[:m.start()].rstrip("\n") + f"\n\n{head}\n\n" + md[m.start():]
            placed.append(e["title"])
    return md, placed


def toc_rows(pages, skip: set[int]) -> list[str]:
    """차례 쪽에서 읽은 제목 조각들(문장으로 끝나는 줄은 뺀다)."""
    return [k for p in pages if p.page_num in skip for l in (p.raw_text or "").splitlines()
            if not re.search(r'다[.!?]?\s*$|[.!?]\s*$', l) for t in re.split(r'[|ㅣ]', l) if len(k := norm(t)) >= 6]


def drop_residue(md: str, entries: list[dict], pages, skip: set[int]) -> tuple[str, int]:
    """차례 쪽 글이 첫 본문 문단 앞에 붙어 남은 것을 뺀다 — 차례 다음 쪽이 시작하는 자리 바로 앞이고, 글이 차례
    제목들로만 되어 있을 때만. → (글, 뺀 한글 수)"""
    after = next((p for p in pages if skip and p.page_num > max(skip) and len(han(p.raw_text or "")) >= 40), None)
    if after is None or (pos := _page_start(md, after)[0]) is None:
        return md, 0
    titles = " ".join([norm(e["title"]) for e in entries] + toc_rows(pages, skip))
    ls = md.rfind("\n", 0, pos) + 1
    for m in re.finditer(r'(?<!\S)\S', md[ls:pos]):
        t = norm(md[ls + m.start():pos])
        if len(t) < 20:
            break
        hit = [i for i in range(len(t) - 5) if t[i:i + 6] in titles]
        if hit and hit[0] == 0 and len({c for i in hit for c in range(i, i + 6)}) >= len(t) * .85:
            return (md[:ls + m.start()].rstrip(" ") + ("\n\n" if m.start() else "") + md[pos:],
                    len(han(md[ls + m.start():pos])))
    return md, 0


# ── 쪽 표지 ──────────────────────────────────────────────────────────────────

def _index(text: str) -> tuple[list[int], str]:
    """본문(머리말과 차례 목록 뒤, 쪽 표지가 더 앞이면 거기부터)의 한글 자리와 한글만 이은 글."""
    toc = re.search(r'(?m)^# 차례\n(?:[ \t]*(?:- .*)?\n)*', text) or re.match(r'(?:>.*\n)+', text)
    start = min([m.end() for m in (toc,) if m] + [m.start() for m in (MARK_RE.search(text),) if m], default=0)
    idx = [i for i in range(start, len(text)) if '가' <= text[i] <= '힣']
    return idx, "".join(text[i] for i in idx)


def _page_start(text: str, page, index: tuple[list[int], str] | None = None) -> tuple[int | None, int]:
    """판독 원문의 쪽 첫 줄이 글에 나오는 자리 → (글자 자리, 앞에서 건너뛴 한글 수). 한 번만 나올 때만 믿는다."""
    idx, flat = index or _index(text)
    skipped = 0
    for line in (page.raw_text or "").splitlines()[:9]:
        k = han(line)
        for off in (0, 3, 7) if len(k) >= 14 else ():
            key = k[off:off + 9]
            if len(key) == 9 and (i := flat.find(key)) >= off and flat.find(key, i + 1) < 0:
                return idx[i - off], skipped
        skipped += len(k)
    k = han(page.raw_text or "")                      # 줄이 짧은 쪽(장 구분·도표) — 줄을 이어 첫머리를 찾는다
    for off in (0, 3, 7):
        key = k[off:off + 9]
        if len(key) == 9 and (i := flat.find(key)) >= off and flat.find(key, i + 1) < 0:
            return idx[i - off], 0
    return None, skipped


def _drift(text: str, pages) -> list[tuple[int, int | None, int, bool]]:
    """[(쪽, 쪽이 시작하는 글자 자리(못 재면 None), 표지와 떨어진 한글 수, 문장 머리에서 시작하나)]"""
    index, by_no, out = _index(text), {p.page_num: p for p in pages}, []
    for m in MARK_RE.finditer(text):
        n = int(m[1])
        if n not in by_no:
            continue
        pos, skipped = _page_start(text, by_no[n], index)
        if pos is None:
            out.append((n, None, 0, False))
            continue
        gap = abs(bisect.bisect_left(index[0], pos) - bisect.bisect_left(index[0], m.start()))
        before = text[:pos].rstrip(" “\"‘'")[-1:]
        out.append((n, pos, max(0, gap - skipped), not skipped and before in ("", "\n", ".", "!", "?")))
    return out


def _put_mark(text: str, at: int, n: int) -> str:
    lead = "" if at == 0 or text[at - 1] == "\n" else "\n"
    return text[:at].rstrip(" ") + f"{lead}[p.{n}]\n" + text[at:].lstrip(" ")


def _spots(text: str, pages, skip: set[int]) -> list[tuple[int, int]]:
    """[(쪽이 시작하는 자리, 쪽)] — 쪽 첫머리가 본문에 한 번만 나오는 쪽만."""
    index, out = _index(text), []
    for p in pages:
        if p.page_num in skip or p.is_blank:
            continue
        pos, skipped = _page_start(text, p, index)
        if pos is None or skipped > 60:
            continue
        if skipped:                                   # 첫 줄(제목 등)이 달리 적혔다 — 그만큼 앞이 정말 그 줄이면 거기로
            i = bisect.bisect_left(index[0], pos)
            lead = han("".join((p.raw_text or "").splitlines()[:9]))[:skipped]
            if i >= skipped and _alike(lead, index[1][i - skipped:i]) >= .5:
                pos = index[0][i - skipped]
        out.append((_sentence_edge(text, pos), p.page_num))
    return out


def _chain(spots: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """쪽 순서대로 자리도 늘어나는 가장 긴 줄기 — 잘못 짚은 한 쪽이 이웃을 막지 않게."""
    best: list[list[tuple[int, int]]] = []
    for at, n in spots:
        best.append(max((b for b in best if b[-1][0] < at), key=len, default=[]) + [(at, n)])
    return max(best, key=len, default=[])


def add_marks(text: str, pages, skip: set[int] = frozenset()) -> tuple[str, list[int]]:
    """본문에 글은 있는데 [p.N] 이 없는 쪽에 표지를 세운다. 찾은 쪽들과 순서가 어긋나는 표지는 먼저 걷는다 —
    잘못 선 표지 몇 개가 나머지를 막아 403쪽 책에 표지가 43개뿐이었다(짐 콜린스)."""
    marks = lambda: [(m.start(), int(m[1])) for m in MARK_RE.finditer(text)]
    spots = _spots(text, pages, skip)
    chain = _chain(spots)
    if len(chain) >= max(5, len(spots) * .9):
        for s, n in reversed(marks()):
            if n not in skip and any((at < s) != (k < n) for at, k in chain if k != n):
                text = text[:s] + text[s + len(f"[p.{n}]\n"):]
        spots = _spots(text, pages, skip)
    have = {n for _, n in marks()}
    spots = [(at, n) for at, n in spots if n not in have]
    # 차례 쪽은 글이 목록으로 갔는데 표지만 본문 속에 남아 뒤 쪽들을 막기도 한다 → 더 뒤 쪽이 처음 나오는 자리 앞으로
    for s, k in marks():
        at = min((x for x, n in marks() + spots if n > k), default=s)
        if k in skip and at < s and not any(n < k and x > at for x, n in marks()):    # 더 앞 쪽 표지를 건너뛰지 않는다
            text = _put_mark(text[:s] + text[s + len(f"[p.{k}]\n"):], at, k)
            text, more = add_marks(text, pages, skip)
            return text, sorted(more)
    good = _chain([(at, n) for at, n in spots if all((s < at) == (k < n) for s, k in marks())])
    for at, n in sorted(good, reverse=True):
        text = _put_mark(text, at, n)
    return text, sorted(n for _, n in good)


def fix_marks(text: str, pages, exact: set[int] = frozenset()) -> tuple[str, dict]:
    """크게 어긋난 [p.N] 을 판독 원문의 쪽 첫 줄 자리로 옮긴다. 글자는 바꾸지 않는다.
    exact: 사람이 '장이 이 쪽에서 시작한다'고 적은 쪽 — 앞 문단에 붙어 있어도 쪽 첫 글자 앞에서 끊는다."""
    moved = []
    by_no = {p.page_num: p for p in pages}
    for n, _, d, clean in _drift(text, pages):
        if d <= (0 if n in exact else 12 if clean else DRIFT_MAX):         # 문장 머리에서 시작하는 쪽은 첫 문장이 앞 쪽에 붙지 않게 바로 앞으로
            continue
        m = re.search(rf'^\[p\.{n}\]\n', text, re.M)
        near = _page_start(text, by_no[n])[0]
        if m is None or near is None:
            continue
        at = near if n in exact else _sentence_edge(text, near)
        nums = [(x.start(), int(x[1])) for x in MARK_RE.finditer(text) if int(x[1]) != n]
        if any((s < at) != (k < n) for s, k in nums):     # 앞뒤 쪽 표지와 순서가 뒤바뀌면 두고 불합격으로 남긴다
            continue
        token = f"[p.{n}]"
        rest = text[at:].lstrip(" ")
        lead = "" if at == 0 or text[at - 1] == "\n" else "\n"
        cut = len(m[0])
        if at > m.start():
            text = text[:m.start()] + text[m.end():at].rstrip(" ") + f"{lead}{token}\n" + rest
        else:
            tail = rest[:m.start() - at - (len(text[at:]) - len(rest))] + text[m.start() + cut:]
            text = text[:at].rstrip(" ") + f"{lead}{token}\n" + tail
        moved.append(n)
    left = [(n, d) for n, _, d, _ in _drift(text, pages) if d > DRIFT_MAX]
    return text, {"moved": moved, "left": left}


def _sentence_edge(text: str, o: int) -> int:
    """o 에 가장 가까운 문장 경계(줄 머리 포함). 가까이 없으면 낱말 경계."""
    ls = text.rfind("\n", 0, o) + 1
    le = text.find("\n", o)
    le = len(text) if le < 0 else le
    if len(han(text[ls:o])) <= 12:
        return ls
    edges = [ls + m.end() for m in _SENT_RE.finditer(text[ls:le])]
    edges = [e for e in edges if len(han(text[min(e, o):max(e, o)])) <= DRIFT_MAX - 20]
    if edges:
        at = min(edges, key=lambda e: abs(e - o))
        return at + 1 if text[at:at + 1] == " " else at
    return text.rfind(" ", ls, o) + 1 or o


# ── 다듬기 ───────────────────────────────────────────────────────────────────

def restore_blanks(text: str, pages, skip: set[int] = frozenset()) -> tuple[str, int]:
    """문제집의 빈칸 '( )' 가운데 정제가 지운 것을 원문에 있던 자리에만 되살린다."""
    if not mc.is_quiz("\n".join(p.raw_text or "" for p in pages)):
        return text, 0
    idx, flat = _index(text)
    puts = []
    for p in pages:
        t = "" if p.page_num in skip else p.raw_text or ""
        for m in mc.BLANK_RE.finditer(t):
            left, right = han(t[:m.start()])[-8:], han(t[m.end():])[:8]
            i = flat.find(left + right)
            if len(left) < 4 or len(right) < 4 or i < 0 or flat.find(left + right, i + 1) >= 0:
                continue
            a, b = idx[i + len(left) - 1] + 1, idx[i + len(left)]
            if not re.search(r'[(（|#]', text[a:b]):
                puts.append((a, b, "( )" + (" " if t[m.end():m.end() + 1].isspace() else "")))
    for a, b, mark in sorted(puts, reverse=True):
        gap = text[a:b]
        text = text[:a] + (gap if "\n" in gap else gap.rstrip() + " ") + mark + text[b:]
    return text, len(puts)


BOX_SHARE = .03       # 글 상자로 빠진 글이 책의 이 몫을 넘으면 주석이 아니라 본문을 표로 잘못 본 것이다


def unbox(pages) -> int:
    """표로 잘못 본 글 상자의 글을 본문의 표식 자리로 되돌린다 → 되돌린 상자 수. 칸(|)이 있는 표와 그림 설명은 그대로,
    짧은 주석뿐인 책도 그대로 둔다(뒤죽박죽 252쪽에서 본문 10%·상자 제목 61개가 빠졌다)."""
    found = []
    for p in pages:
        for f in p.figures or []:
            if (m := re.match(r'\[표 (\d+)\]\s*', f)) and "|" not in f and not f[m.end():].startswith("[그림]"):
                found.append((p, f, f"⟨TABLE:{p.page_num}-{m[1]}⟩", re.sub(r'(?m)^> ?(?:\[주\] ?)?', '', f[m.end():]).strip()))
    if sum(len(han(t)) for *_, t in found) < BOX_SHARE * max(1, sum(len(han(p.raw_text or "")) for p in pages)):
        return 0
    for p, f, token, t in found:
        raw = p.raw_text or ""
        p.raw_text = raw.replace(token, t) if token in raw else (raw + "\n" + t).strip()
        p.corrected_text, p.figures = "", [x for x in p.figures if x is not f]
    return sum(bool(t) for *_, t in found)


def read_layer(pdf: Path, saved: Path, stop: Path) -> tuple[list, dict] | None:
    """글자가 든 PDF → 판독 원문. 글자층을 그대로 쓰고, 글자가 없거나 깨진 쪽만 이 PC 에서 그림으로 읽는다."""
    import ocr_gradio as og
    from core import page_store, pdf_text_layer as tl
    info, pages = tl.analyze(pdf, repair=True), []
    for n, t in enumerate(info.pages, 1):
        page = og._finalize_digital(t, n)
        if n in info.garbled_pages or tl.real_chars(t) < tl.MIN_PAGE_CHARS:
            if stop.exists():
                return None
            got = og._process_page(og._render_page(pdf, n), n, "kor+eng", False, True, False, False, 0, correct=False)[0]
            page = got if not got.is_blank and (got.raw_text or "").strip() else page
        pages.append(page)
    meta = {"source": pdf.name, "total_pages": len(pages), "notes": [LAYER_NOTE],
            "options": {"cleanup": True, "front_matter": False, "llm_correct": False}}
    page_store.save(saved, pages, meta)
    return pages, meta


def _page_no(row: str) -> list[tuple[str, int]]:
    """쪽번호가 앞이나 뒤에 붙은 줄 → [(나머지 글, 쪽번호)]. '02_천사들의 창조 17' 은 어느 쪽 숫자가 쪽번호인지 모르니 둘 다."""
    out = []
    if m := re.fullmatch(r'\s*(\d{1,3})(?=\D|$)(.*)', row):
        out.append((norm(m[2]), int(m[1])))
    if m := re.fullmatch(r'(.*\D)(\d{1,3})\s*', row):
        out.append((norm(m[1]), int(m[2])))
    return out


def strip_running(pages, kept: dict[str, list[str]] | None = None) -> int:
    """글자가 든 PDF 의 머리글·꼬리글 줄을 쪽 맨 위·맨 아래에서 뺀다 — 두면 쪽을 넘는 문장 가운데 끼어든다('걱정하 마음 전쟁 끝내기 지 않겠어').
    빼는 줄: 책 전체와 어긋남 없는 쪽번호가 붙은 되풀이 줄, 쪽번호만 있는 줄, 쉰 쪽에 한 번 넘게(8번 이상) 같은 끝에 똑같이 나오는 줄,
    뺀 쪽번호 바로 안쪽에 있고 네 쪽 안에서 또 나오는 줄(장 이름, 세 번 이상).
    kept: 뺀 줄을 쪽마다 담는다 — 장 제목이 머리글에만 인쇄된 책은 이것으로 제목 자리를 본다."""
    rows = {p.page_num: [l for l in (p.raw_text or "").split("\n")] for p in pages}
    ends = lambda n: [(e, i) for e in (0, -1) if (i := next((k for k in (range(len(rows[n])) if e == 0 else range(len(rows[n]) - 1, -1, -1))
                                                            if rows[n][k].strip()), None)) is not None]
    gone, cut = 0, set()
    for _ in range(4):                                     # 쪽번호 줄 안쪽에 머리글 줄이 또 있다
        same, gaps, named, seen = Counter(), Counter(), Counter(), {}
        for n in rows:
            for e, i in ends(n):
                same[e, norm(rows[n][i])] += 1
                seen.setdefault((e, norm(rows[n][i])), []).append(n)
                for rest, no in _page_no(rows[n][i]):
                    gaps[no - n] += 1
                    named[e, rest, no - n] += 1
        gap = gaps.most_common(1)[0][0] if gaps and gaps.most_common(1)[0][1] >= 8 else None
        before = gone
        for n in rows:
            for e, i in ends(n):
                row = rows[n][i]
                numbered = any(no - n == gap and (not rest or named[e, rest, gap] >= 3) for rest, no in _page_no(row))
                chapter = (n, e) in cut and same[e, norm(row)] >= 3 and any(0 < abs(n - o) <= 4 for o in seen[e, norm(row)])
                if numbered or len(norm(row)) >= 4 and (chapter or same[e, norm(row)] >= max(8, len(rows) * .02)):
                    rows[n][i] = ""
                    cut.add((n, e))
                    if kept is not None:
                        kept.setdefault(str(n), []).append(row.strip())
                    gone += 1
        if gone == before:
            break
    for p in pages:
        if gone and p.raw_text:
            text = "\n".join(rows[p.page_num])
            if text != p.raw_text:
                p.raw_text, p.corrected_text = text, ""         # 정제본이 남아 있으면 다음 단계가 그것을 쓴다
    return gone


def tidy(md: str) -> tuple[str, int, int]:
    """빈 제목 줄과 내용 없는 표 표지를 지운다 → (글, 빈 제목 수, 빈 표 표지 수). 표지 사이에 낀 [p.N] 은 살린다."""
    md, a = re.subn(r'(?m)^#{1,6}[ \t]*\n?(?=\n|\Z)|^#{1,6}[ \t]*\n', '', md)
    md, b = re.subn(r'<!-- ((?:표|도식) p\d+-\d+) -->\n(\[p\.\d+\]\n)?\s*<!-- /\1 -->\n?', lambda m: m[2] or '', md)
    return re.sub(r'\n{3,}', '\n\n', md), a, b


# ── 제목이 선 쪽 ─────────────────────────────────────────────────────────────

def _printed_on(title: str, pages, skip: set[int], running: dict[str, list[str]] | None = None) -> set[int]:
    """제목이 따로 선 줄(네 줄까지 이어)로 인쇄된 쪽들. running: 빼 둔 머리글(strip_running 의 kept)."""
    key, out = norm(title), set()
    bare = re.sub(r'^\d{1,2}(?=\D)', '', key)              # 장 번호는 다른 줄에 따로 인쇄되기도 한다
    keys = {key, bare} if len(bare) >= 6 else {key}
    for p in pages:
        if p.page_num in skip or not key:
            continue
        if any(norm(l) in keys or re.sub(r'^\d+|\d+$', '', norm(l)) in keys for l in (running or {}).get(str(p.page_num), [])):
            out.add(p.page_num)
            continue
        rows = [k for l in (p.raw_text or "").splitlines() if (k := norm(l))]
        for i in range(len(rows)):
            if any((s := "".join(rows[i:i + k])) in keys or re.sub(r'^\d{1,3}(?=\D)|(?<=\D)\d{1,3}$', '', s) in keys for k in (1, 2, 3, 4)):
                out.add(p.page_num)
                break
    return out


def _told(md: str, said: dict[str, int] | None) -> dict[str, set[int]]:
    """사람이 적은 '제목 @쪽' → 그 제목이 서야 할 쪽. 그 쪽에 표지가 없으면(그림뿐인 쪽) 다음 표지의 쪽도 된다."""
    marks = [int(n) for n in MARK_RE.findall(md)]
    return {t: {n, min((m for m in marks if m >= n), default=n)} for t, n in (said or {}).items()}


def settle_heads(md: str, pages, skip: set[int], said: dict[str, int] | None = None, running: dict | None = None) -> tuple[str, list[str]]:
    """제목을 인쇄된 쪽에 세운다 → (글, 옮긴 제목). said: 사람이 정한 {제목(norm): 쪽} — 인쇄된 자리보다 먼저다.
    ① 쪽 표지 바로 앞에 선 제목은 표지 뒤로(그 제목이 앞쪽에 인쇄돼 있으면 그대로). ② 처음 인쇄된 쪽보다 앞이나, 꼭 한 쪽에만 인쇄됐는데 딴 쪽에 선 제목은 그 쪽으로."""
    where: dict[str, set[int]] = {}
    told = _told(md, said)
    on = lambda l: where[l] if l in where else where.setdefault(l, told.get(norm(l)) or _printed_on(l.lstrip("# "), pages, skip, running))
    body = max(skip, default=0)                             # 차례보다 앞의 쪽은 본문 제목 자리가 아니다
    L, i, cur = md.split("\n"), 0, 0
    while i < len(L):
        if m := MARK_RE.fullmatch(L[i].strip()):
            k = i
            while k and (not L[k - 1].strip() or _HEADING_RE.match(L[k - 1]) and L[k - 1] != "# 차례" and not (cur and cur in on(L[k - 1]))):
                k -= 1
            while k < i and not L[k].strip():
                k += 1
            if k < i:
                L[k:i + 1] = [L[i], *L[k:i]]
            cur = int(m[1])
        i += 1
    moved, cur, starts = [], 0, {}
    first = next((k for k, l in enumerate(L) if MARK_RE.fullmatch(l.strip())), len(L))
    for i in range(first, len(L)):
        if m := MARK_RE.fullmatch(L[i].strip()):
            cur = int(m[1])
            starts[cur] = i
        elif _HEADING_RE.match(L[i]) and (len(norm(L[i])) >= 6 or norm(L[i]) in told) and cur not in on(L[i]) \
                and (own := [n for n in on(L[i]) if n > body]) and (len(own) == 1 or cur < min(own) or norm(L[i]) in told):    # 여러 쪽이면 첫 쪽이 제자리
            moved.append((i, max(own) if norm(L[i]) in told else min(own)))
    # 앞뒤 순서를 지키는 것만 옮긴다 — 뒤집히면 자리를 잘못 안 것이다
    into: dict[int, list[str]] = {}
    done = []
    for i, n in moved:
        if n in starts:
            into.setdefault(n, []).append(L[i])
            done.append(L[i].lstrip("# "))
            L[i] = None
    for n in sorted(into, reverse=True):
        a = starts[n] + 1
        b = next((k for k in range(a, len(L)) if L[k] is not None and MARK_RE.fullmatch(L[k].strip())), len(L))
        for head in reversed(into[n]):
            at = next((k for k in range(a, b) if L[k] and norm(L[k]) == norm(head)), None)
            if at is None:
                L[a:a] = [head, ""]
            else:
                L[at] = head
    return re.sub(r'\n{3,}', '\n\n', "\n".join(l for l in L if l is not None)), done


def wrong_heads(md: str, pages, skip: set[int], said: dict[str, int] | None = None, running: dict | None = None) -> list[str]:
    """인쇄된 쪽을 아는데 딴 쪽에 선 제목."""
    out, cur, told = [], 0, _told(md, said)
    for l in md.split("\n"):
        if m := MARK_RE.fullmatch(l.strip()):
            cur = int(m[1])
        elif cur and _HEADING_RE.match(l) and (len(norm(l)) >= 6 or norm(l) in told) \
                and (on := told.get(norm(l)) or _printed_on(l.lstrip("# "), pages, skip, running)) and cur not in on:
            out.append(l.lstrip("# "))
    return out


# ── 누락 대조 ────────────────────────────────────────────────────────────────

_LETTER_RE = re.compile(r'[^\W\d_]')
_all = lambda t: re.sub(r'[\W_]', '', t).lower()          # norm 은 일본 글자를 버린다


def restore_rows(md: str, pages, skip: set[int]) -> tuple[str, list[str]]:
    """글자가 든 PDF 의 줄인데 그 쪽 둘레에 없는 것을 되살린다 → (글, 되살린 줄). 정제가 외국어 줄·되풀이되는 인용을 잡음으로 지운다.
    바로 앞 줄이 있는 문단 뒤에 넣고, 앞 줄을 못 찾으면 넣지 않는다(판정에서 '없는 줄' 로 센다)."""
    parts = re.split(r'(?m)^(?=\[p\.\d+\]$)', md)
    at = {int(m[1]): i for i, x in enumerate(parts) if (m := MARK_RE.match(x))}
    put = []
    for p in pages:
        i = at.get(p.page_num)
        if i is None or p.page_num in skip or p.page_num <= max(skip, default=2):
            continue
        near = _all("".join(parts[max(1, i - 1):i + 2]))
        grams, rows = _grams(near), [l.strip() for l in (p.raw_text or "").splitlines() if l.strip()]
        group: list[str] = []
        prev = ""
        for l in [*rows, ""]:
            k = _all(l)
            lost = len(_LETTER_RE.findall(l)) >= 10 and "TABLE:" not in l and sum(g in grams for g in _grams(k)) < len(_grams(k)) * .5
            if lost:
                group.append(l)
                continue
            if group and len(prev) >= 6:
                paras = re.split(r'(\n\s*\n)', parts[i])
                spot = next((q for q in range(len(paras) - 1, -1, -1) if prev[-12:] in _all(paras[q]) and paras[q][:1] not in "|<"), None)
                if spot is not None:
                    paras[spot] = paras[spot].rstrip("\n") + "\n\n" + "\n".join(group) + "\n"
                    parts[i] = "".join(paras)
                    put += group
            if k:
                group, prev = [], k
    return re.sub(r'\n{3,}', '\n\n', "".join(parts)), put

def _grams(t: str) -> set[str]:
    return {t[i:i + 5] for i in range(len(t) - 4)}


def lost_lines(lines, *kept: str) -> list[str]:
    """한글 10자 이상인 줄 가운데 5글자 묶음의 절반도 kept 에 없는 줄."""
    have = set().union(*(_grams(han(k)) for k in kept))
    out = []
    for l in lines:
        k = han(l)
        if len(k) >= 10:
            g = [k[i:i + 5] in have for i in range(len(k) - 4)]
            if sum(g) / len(g) < .5:
                out.append(l.strip())
    return out


def raw_lines(pages, skip: set[int]) -> list[str]:
    """누락을 대조할 원문 줄 — 차례 쪽과 여러 쪽에 되풀이되는 머리글은 뺀다(정제가 일부러 지운다)."""
    rows = [l for p in pages if p.page_num not in skip for l in page_text(p).splitlines()]
    seen = Counter(han(l) for l in rows)
    return [l for l in rows if seen[han(l)] < 3]


# ── 쪽이 빠진 PDF 에 판독 원문 맞추기 ────────────────────────────────────────

def _alike(a: str, b: str) -> float:
    ga, gb = {a[i:i + 3] for i in range(len(a) - 2)}, {b[i:i + 3] for i in range(len(b) - 2)}
    return len(ga & gb) / max(1, min(len(ga), len(gb)))


def align_raw(pages: list, total: int, read) -> tuple[list, dict[int, int]] | None:
    """판독 원문 pages 가 지금 PDF(total 쪽)에서 나온 것인지 몇 쪽만 읽어 확인하고, PDF 에서 빠진 쪽은 원문에서도 뺀다.

    read(n): PDF n쪽을 읽은 글(로컬 OCR). 앞에서 n쪽까지 빠진 쪽 수는 줄지 않으므로 둘로 나눠 가며 찾는다.
    → (맞춘 쪽들, {옛 쪽: 새 쪽}). 확인하지 못하면 None(다시 읽어야 한다)."""
    gap = len(pages) - total
    if gap < 0 or total < 1:
        return None
    got: dict[int, int | None] = {}

    def shift(n: int) -> int | None:
        if n not in got:
            t = han(read(n))
            like = [_alike(t, han(page_text(pages[n - 1 + s]))) for s in range(gap + 1)]
            # 겉표지와 속표지처럼 닮은 쪽이 둘이면 앞의 것 — 점수 몇 점 차이로 뒤를 고르면 앞뒤가 뒤집힌다
            ok = [s for s, v in enumerate(like) if v >= max(.6, max(like) - .1)] if len(t) >= 40 else []
            got[n] = ok[0] if ok else None
        return got[n]

    def near(n: int, lo: int, hi: int) -> tuple[int, int] | None:
        for d in (0, 1, -1, 2, -2, 3, -3):           # 그림뿐인 쪽이면 옆 쪽으로
            if lo <= n + d <= hi and (s := shift(n + d)) is not None:
                return n + d, s
        return None
    marks = [x for q in (1, total // 3, total * 2 // 3, total) if (x := near(max(1, q), 1, total))]
    marks = sorted(dict(marks).items())
    if len(marks) < min(3, total) or any(b[1] < a[1] for a, b in zip(marks, marks[1:])):
        return None
    points = [(0, 0), *marks, (total + 1, gap)]
    gone: list[int] = []

    def split(a: tuple[int, int], b: tuple[int, int]) -> bool:
        if a[1] == b[1]:
            return True
        if b[0] - a[0] == 1:                           # PDF a쪽 다음에 원문 몇 쪽이 빠졌다
            gone.extend(range(a[0] + a[1] + 1, b[0] + b[1]))
            return True
        mid = near((a[0] + b[0]) // 2, a[0] + 1, b[0] - 1)
        if mid is None:                                # 사이가 모두 그림·빈 쪽 — 글이 없는 원문 쪽을 뺀다
            thin = sorted(range(a[0] + a[1] + 1, b[0] + b[1]), key=lambda n: len(han(page_text(pages[n - 1]))))
            gone.extend(thin[:b[1] - a[1]])
            return True
        return a[1] <= mid[1] <= b[1] and split(a, mid) and split(mid, b)
    if not all(split(a, b) for a, b in zip(points, points[1:])) or len(gone) != gap:
        return None
    kept = [i for i in range(1, len(pages) + 1) if i not in set(gone)]
    left = [pages[i - 1] for i in kept]
    for i, p in enumerate(left, 1):
        p.page_num = i
        fix = lambda t: re.sub(r'(⟨TABLE:p?)\d+', rf'\g<1>{i}', re.sub(r'((?:표|도식) p)\d+(-\d+)', rf'\g<1>{i}\g<2>', t))
        p.raw_text, p.corrected_text, p.figures = fix(p.raw_text or ""), "", [fix(f) for f in p.figures]
    return left, {old: new for new, old in enumerate(kept, 1)}


# ── 한 권 ────────────────────────────────────────────────────────────────────

def rebuild_book(raw: Path, stem: str, pdf_name: str, info_file: Path, figures_from: Path | None = None,
                 old_toc: list[dict] | None = None) -> tuple[str, dict]:
    """판독 원문 파일 → (새 MD, 한 일). figures_from: 표·도식 보관분을 찾을 옛 MD 경로.
    old_toc: 옛 MD 의 차례 — 스스로 만든 차례보다 본문과 더 맞으면 쓴다. 판독 원문의 쪽을 맞춘 책(meta 의 renumbered)은 보관분의 쪽 번호도 옮겨 끼운다."""
    import ocr_gradio
    import reprocess_book as rb
    from core import figure_enrich, object_place, remake_md, toc_headings, user_typos, writer
    from core.types import OutputFormat
    first, pages, meta = rb.refine_from_pages(raw)
    info = rb.read_book_info(info_file)
    text = user_typos.apply(first)[0]
    for pat, rep in info.get("subs", []):
        text = re.sub(pat, rep, text)
    hints = []
    for e in info.get("toc", []):                     # '프롤로그 _ 변신 @6' = PDF 6쪽 앞에 세운다
        if _HINT_RE.search(e["title"]) and e["page"]:
            e["title"], n, e["page"] = _HINT_RE.sub("", e["title"]), e["page"], None
            hints.append((e, n))
    auto, body = remake_md.parse_result(text)
    guess = re.search(r'장·절: ((?:차례 쪽이 없어|차례를 찾지 못해)[^\n]*)', first[:20000]) if not info.get("toc") else None
    printed = info.get("toc") or auto
    if not info.get("toc") and len(printed) > 1 and printed[1]["level"] <= printed[0]["level"] \
            and norm(printed[0]["title"]) == mc.book_title(first):
        printed = printed[1:]                         # 차례 쪽 맨 위에 인쇄된 책 이름
    old_toc = None if info.get("toc") else old_toc
    skip = toc_pages(printed, pages) or toc_pages(old_toc or [], pages)
    printed = printed if info.get("toc") else printed_order(printed, pages, skip)
    report = {"dropped": 0, "reordered": [], "placed": [], "located": [], "blanks": 0, "unsure": [], "old_toc": False, "from_info": bool(info.get("toc"))}
    if printed:
        base, report["dropped"] = drop_guessed(body, auto + printed + (old_toc or []), pages, skip)

        def match(toc: list[dict]):
            order, report["reordered"] = body_order(toc, pages, skip)
            want = [dict(toc[i]) for i in order]
            if info.get("toc"):
                return order, *remake_md.rebuild(base, want)
            # 차례를 스스로 만든 책 — 제목 글자·띄어쓰기를 본문과 맞춘다
            head = "# 차례\n\n" + "\n".join("  " * (e["level"] - 1) + "- " + e["title"] for e in want) + "\n\n"
            return order, *remake_md.rebuild(head + base)
        order, entries, body, note = match(printed)
        if old_toc:
            count = lambda es, text: len({norm(e["title"]) for e in es} & {norm(l) for l in text.split("\n") if _HEADING_RE.match(l)})
            other = match(old_toc)
            if count(other[1], other[2]) > count(entries, body):
                printed, (order, entries, body, note), report["old_toc"] = old_toc, other, True
            else:
                order, entries, body, note = match(printed)       # report["reordered"] 도 되돌린다
        if not info.get("toc"):
            heads = {norm(l) for l in body.split("\n") if _HEADING_RE.match(l)}
            missing = {norm(printed[i]["title"]) for i, e in zip(order, entries) if norm(e["title"]) not in heads}
            cut, report["split"] = split_joined(printed, missing, pages, skip)
            if report["split"]:
                printed = printed_order(cut, pages, skip)
                order, entries, body, note = match(printed)
        body, report["confirmed"] = place_confirmed(body, entries, pages, skip)
        body, report["located"] = place_located(body, entries, pages, skip)
        toc_text = "" if info.get("toc") else "".join(norm(p.raw_text or "") for p in pages if p.page_num in skip)
        body, report["placed"], report["unsure"] = place_parents(body, entries, toc_text)
        back = sorted(range(len(order)), key=order.__getitem__)
        entries = [entries[k] for k in back] if len(entries) == len(order) else entries
    else:
        entries, body, note = remake_md.rebuild(text)
    head = {"name": pdf_name, "pages": len(pages), "front": body[:5000],
            **{k: info[k] for k in ("book", "author", "basis") if k in info}}
    logs: list[str] = []
    _, md = ocr_gradio._structured_texts(body, {"toc_entries": entries, "toc_note": note}, OutputFormat.MD, logs,
                                         [(p.page_num, writer.place_tables(p.corrected_text, [p]))
                                          for p in pages if not p.is_blank], head)
    if figures_from is not None:
        keep, figure_enrich.CACHE_DIR = figure_enrich.CACHE_DIR, rb.OUT_DIR / "_표도식"
        try:
            if meta.get("renumbered"):
                old = figure_enrich._read_cache(figures_from)
                cache = {new: old[n]["md"] for n, new in meta["renumbered"].items() if old.get(n, {}).get("md")}
                md, got = object_place.put(figure_enrich.fence_diagrams(md), cache, figure_enrich._finish)
            else:
                md, got = figure_enrich.apply_cached(md, figures_from)
        finally:
            figure_enrich.CACHE_DIR = keep
        report["figures"] = got["done"]
    md, report["empty_heads"], report["empty_tables"] = tidy(md)
    md, report["residue"] = drop_residue(md, auto + printed, pages, skip)
    md, report["marks_added"] = add_marks(md, pages, skip)
    # 차례 쪽은 글이 목록으로 옮겨져 제자리를 잴 수 없다
    md, marks = fix_marks(md, [p for p in pages if p.page_num not in skip], {n for _, n in hints})
    md, by_hint = place_hints(md, hints)
    md, report["blanks"] = restore_blanks(md, pages, skip)
    md, report["heads_moved"] = settle_heads(md, pages, skip, said := {norm(e["title"]): n for e, n in hints}, meta.get("running"))
    report["said"], report["running"] = said, meta.get("running")
    report["rows_back"] = []
    if LAYER_NOTE in meta.get("notes", []):
        md, report["rows_back"] = restore_rows(md, pages, skip)
    report.update(marks_moved=marks["moved"], marks_left=marks["left"], toc_pages=sorted(skip), logs=logs)
    report["placed"] += by_hint
    st = mc.toc_state(md)
    if entries:
        note = f"차례 {st['toc']}항목 중 {st['found']}개를 본문 제목으로 정비"
        if report["placed"]:
            note += f" · 이 중 {len(report['placed'])}개는 본문에 제목 글자가 없어 차례를 보고 자리를 정함"
        if st["missing"]:
            note += " · 본문에서 못 찾음: " + ", ".join(st["missing"][:3]) + (" 등" if len(st["missing"]) > 3 else "")
        note = f"{guess[1]} · {note}" if guess else note
        md = re.sub(r'(?m)^> - 장·절: .*$', lambda _: f"> - 장·절: {note}", md, count=1)
    report["order"] = [toc_headings._heading(e) for e in entries]
    return md, {**report, "pages": pages}


def judge(old: str, new: str, rep: dict, total: int) -> tuple[list[str], dict, dict]:
    """→ (불합격 까닭, 옛 수치, 새 수치). 까닭이 하나라도 있으면 교체할 수 없다."""
    from core import remake_md
    pages, skip = rep["pages"], set(rep["toc_pages"])
    blank = skip | {p.page_num for p in pages if p.is_blank or len(han(p.raw_text or "")) < 30}     # 장 구분 쪽(30자 미만)과 차례 쪽은 표지를 따지지 않는다 — 차례 쪽 글은 목록으로 갔다
    was = mc.header(old)["pages"]
    a, b = mc.measure(old, was, blank if was == total else None), mc.measure(new, total, blank)
    why = []
    if len(pages) != total:
        why.append(f"판독 {len(pages)}쪽 / PDF {total}쪽")
    if failed := [p.page_num for p in pages if "처리 오류" in (p.review_reason or "")]:
        why.append(f"읽지 못한 쪽 {failed[:5]}")
    if not b["toc"] or b["guessed"]:
        why.append("차례 쪽을 찾지 못함(제목은 추정)" if b["toc"] else "차례를 찾지 못함")
    if b["lost_chapters"]:
        why.append(f"본문에 없는 장 제목 {len(b['lost_chapters'])}: " + ", ".join(b["lost_chapters"][:3]))
    multi = len({l.split(" ")[0] for l in rep["order"]}) > 1
    if doubt := [t for t in rep["unsure"] if mc.is_chapter({"title": t, "level": next(
            (l.count("#", 0, 6) for l in rep["order"] if l.lstrip("# ") == t), 2)}, multi)]:
        why.append(f"자리를 확신할 수 없는 장 제목 {len(doubt)}: " + ", ".join(doubt[:3]))
    if b["toc"] and b["rate"] < mc.RATE_GOOD:
        why.append(f"차례 정비율 {b['rate']:.0%}")
    if b["breaks"] > len(rep["reordered"]) * 2:
        why.append(f"제목 순서 어긋남 {b['breaks']}")
    b["wrong_heads"] = wrong_heads(new, pages, skip, rep.get("said"), rep.get("running"))
    if len(b["wrong_heads"]) > max(1, b["heads"] * .03):
        why.append(f"인쇄된 쪽과 다른 쪽에 선 제목 {len(b['wrong_heads'])}: " + ", ".join(b["wrong_heads"][:3]))
    if rep["marks_left"]:
        why.append(f"자리가 어긋난 쪽 표지 {len(rep['marks_left'])}")
    if not b["marks_sorted"]:
        why.append("쪽 표지 순서 어긋남")
    if len(b["marks_missing"]) > max(3, total * .05):
        why.append(f"글이 있는데 표지가 없는 쪽 {len(b['marks_missing'])}")
    if b["empty_heads"] or b["empty_tables"]:
        why.append("빈 제목·빈 표 표지 남음")
    if b["broken"] > a["broken"]:
        why.append("깨진 글자 늘어남")
    if b["empty_paren"] > max(a["empty_paren"], mc.PAREN_OK):
        why.append(f"빈 괄호 {a['empty_paren']} → {b['empty_paren']}")
    if b["diagrams"] < a["diagrams"] or b["table_rows"] < a["table_rows"] * .8:
        why.append("표·도식 줄어듦")
    rows = raw_lines(pages, skip)
    b["lost_raw"] = lost_lines(rows, remake_md.parse_result(new)[1])   # 차례 목록에만 남은 글은 사라진 것이다
    if len(b["lost_raw"]) > max(5, len(rows) * .01):
        why.append(f"판독했는데 새 MD 에 없는 줄 {len(b['lost_raw'])}")
    old_rows = [l for l in old.split("\n") if l[:1] not in (">", "-", "#", "|", "<", "[")]
    b["lost_old"] = lost_lines([s for l in old_rows for s in re.split(r'(?<=[.!?])\s', l)], new, *(page_text(p) for p in pages))
    if len(han("".join(b["lost_old"]))) > max(300, len(han(old)) * .01):
        why.append(f"옛 MD 에만 있는 글 {len(b['lost_old'])}문장")
    titles = {k for l in rep["order"] if len(k := norm(l)) >= 6} | set(toc_rows(pages, skip))
    if glued := [l for l in new.split("\n") if len(l) > 60 and not l.startswith((">", "|", "#", "-"))
                 and sum(t in norm(l) for t in titles) >= 4]:
        why.append(f"본문에 남은 차례 조각 {len(glued)}")
    letters = lambda t: len(re.findall(r'[가-힣A-Za-z]', re.sub(r'(?m)^(?:\[p\.\d+\]|\|.*)$', '', t)))
    had, has = (letters(remake_md.parse_result(t)[1]) for t in (old, new))
    if not a["toc"]:                                  # 옛 MD 는 차례 쪽 글이 본문에 섞여 있었다
        had -= sum(letters(p.raw_text or "") for p in pages if p.page_num in skip)
    if (less := 1 - has / max(1, had)) > SHRINK_OK:
        why.append(f"본문이 {less:.1%} 줄어듦(옛 MD 에만 있는 글 {len(b['lost_old'])}문장 — 점검표의 그 칸을 보세요)")
    sa, sb = mc.score(a, mc.header(old)["pages"])[0], mc.score(b, total)[0]
    a["score"], b["score"] = sa, sb
    if not why and (sb > sa or sb == sa and not rep.get("proofed")):
        why.append("옛 MD 보다 나아진 것이 없음")
    return why, a, b
