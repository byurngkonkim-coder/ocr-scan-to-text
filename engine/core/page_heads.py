"""쪽 모양으로 제목 찾기 R-25 — 2026-12-26.

차례를 못 읽은 책은 장·소제목이 평문이 되거나 본문 첫 문장에 붙었다(책 분량 결과 56개 중 29개가 제목 2개 이하).
사람이 제목을 알아보는 단서 — 큰 글씨, 가운데, 위아래 빈자리 — 를 줄 상자에서 재어 책의 뼈대(차례)를 먼저 세운다.
쪽에서는 후보와 크기만 적고(candidates), 제목인지와 단계는 책 전체를 본 뒤 정한다(outline).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

import numpy as np

from core.side_blocks import _units

_LINES, _UNITS = 3, 30       # 제목 하나의 최대 줄 수, 한 줄의 최대 글자 수
_GAP = .9                    # 위아래 빈자리(본문 줄 높이 배수)
_BIG, _CENTER = 1.16, 1.03   # 본문 대비 글자 폭 — 왼쪽에 놓인 제목 / 가운데 놓인 제목
_LONE = 2.5                  # 본문만 한 글씨라도 위아래가 이만큼 비고 짧으면 소제목(메타인지의힘 75쪽)
_SPEECH_RE = re.compile(r"^[“\"]|[?!…”\"]\s*$")      # 본문만 한 글씨의 대화·물음 한 줄은 제목이 아니다
_NO_RE = re.compile(r"\d{1,2}\s*(?![장부편강](?:\s|$)|[개명권년월일번살]|가지|시간|세기|퍼센트)[가-힣]")             # '2 인간을 탁월한…'
_COLOPHON_RE = re.compile(r"초판\s*\d*\s*쇄|ISBN|출판\s*(?:신고|등록)")       # 판권 쪽
_REPEAT = 3                  # 이만큼 여러 쪽에 되풀이되면 머리글
_SHARE = .25                  # 한 쪽에서 큰 글 여럿이 이만큼을 차지하면 제목이 아니라 띄어 쓴 인용·시
_MIN = 5                     # 책 전체에서 이보다 적으면 뼈대로 쓰지 않는다
_LABEL_RE = re.compile(r"\s*(?:제\s*\d+\s*[장부편강]|\d+\s*[장부편강]|(?:PART|CHAPTER|Part|Chapter)\s*\d+)\b")
_NOT_TITLE_RE = re.compile(r"[.。,:;]\s*$|다[.\"”']*\s*$|^\s*[*※•·\-–—=(\[<|⟨>]|^.축\s*:|^[\d\s.,%~\-/()]+$")


def candidates(lines: list[str], boxes) -> dict | None:
    """쪽의 제목 후보 — {'body': 본문 글자 폭(모르면 None), 'heads': [[줄들, 글자 폭, 가운데인가]]}."""
    n = len(lines)
    if not n or n != len(boxes):
        return None
    b = [np.asarray(x, float) for x in boxes]
    x0, x1 = [v[:, 0].min() for v in b], [v[:, 0].max() for v in b]
    y0, y1 = [v[:, 1].min() for v in b], [v[:, 1].max() for v in b]
    units = [_units(l) for l in lines]
    size = [(x1[i] - x0[i]) / max(units[i], 1) for i in range(n)]
    lo, hi = min(x0), max(x1)
    wide = [i for i in range(n) if x1[i] - x0[i] >= .7 * (hi - lo) and units[i] >= 18]
    known = len(wide) >= 3
    h = float(np.median([y1[i] - y0[i] for i in (wide if known else range(n))]))
    segs, cur = [], [0]
    for i in range(1, n):
        if y0[i] - y1[i - 1] >= _GAP * h:
            segs.append(cur); cur = []
        cur.append(i)
    segs.append(cur)
    heads = []
    far = lambda i: i in (0, n) or y0[i] - y1[i - 1] >= _LONE * h
    lone = [s for s in segs if len(wide) >= 8 and far(s[0]) and far(s[-1] + 1) and s[0] > 0 and s[-1] < n - 1
            and len(s) <= 2 and max(units[i] for i in s) <= 20]
    lone = lone if len(lone) <= 3 else []        # 띄엄띄엄 놓인 짧은 줄이 많으면 시·인용
    for s in segs:
        ls = [lines[i].strip() for i in s]
        if any(len(re.findall(r"[一-鿿]", l)) >= 2 and not re.search(r"[가-힣]\s*\(?[一-鿿]+\)?$", l) for l in ls) or any(
                re.search(r"\([가-힣 ]{4,}\)$", l) or l.startswith("자왈") for l in ls):
            continue             # 한문 원문 줄과 그 독음은 제목이 아니다(논어)
        if (len(s) > _LINES or max(units[i] for i in s) > _UNITS or _NOT_TITLE_RE.search(ls[-1])
                or _NOT_TITLE_RE.search(ls[0].rstrip(", ")) and not _LABEL_RE.match(ls[0]) or len(re.findall(r"[가-힣A-Za-z]", "".join(ls))) < 2 and not _LABEL_RE.match(ls[0])):
            continue
        if min(x0[i] for i in s) > lo + .12 * (hi - lo) and abs(sum(x0[i] + x1[i] for i in s) / len(s) / 2 - (lo + hi) / 2) > .08 * (hi - lo):
            continue             # 왼끝도 가운데도 아닌 짧은 글 — 도식·그림 속 이름표
        mid = [abs((x0[i] + x1[i]) / 2 - (lo + hi) / 2) < .04 * (hi - lo) and x0[i] - lo > .08 * (hi - lo) for i in s]
        rest = [size[i] for i in range(n) if i not in s and units[i] >= 8]
        own = float(np.median([size[i] for i in s]))
        if known and own > 1.9 * float(np.median([size[i] for i in wide])) and float(np.median([y1[i] - y0[i] for i in s])) < 1.2 * h:
            continue             # 줄 높이는 그대로인데 폭만 넓다 — 글자를 놓쳐 읽은 줄(논어 '이니라')
        if s in lone and .97 <= own / float(np.median([size[i] for i in wide])) and x0[s[0]] - lo < 1.5 * h:
            heads.append([ls, round(own, 1), "외딴 줄"])
            continue
        if not all(mid) and sum(.93 * own <= z <= 1.08 * own for z in rest) >= max(2, .1 * len(rest)):
            continue             # 같은 쪽의 다른 줄도 비슷하게 크다 — 띄어 쓴 인용·시
        heads.append([ls, round(float(np.median([size[i] for i in s])), 1), bool(known and all(mid))])
    return {"body": round(float(np.median([size[i] for i in wide])), 1) if known else None, "heads": heads,
            "total": round(sum(units), 1)}


def _key(t: str) -> str:
    return re.sub(r"[^가-힣A-Za-z0-9]", "", t)


def outline(pages: list[dict | None]) -> list[tuple[int, list[str], int]]:
    """책 전체의 쪽 후보 → [(쪽 자리, 제목 줄들, 단계)]. 뼈대가 될 만큼 없으면 []."""
    bodies = [p["body"] for p in pages if p and p["body"]]
    if not bodies:
        return []
    body = float(np.median(bodies))
    got = [(i, ls, size / body) for i, p in enumerate(pages) if p for ls, size, mid in p["heads"]
           if mid == "외딴 줄" or size / body >= (_CENTER if mid else _BIG) or _LABEL_RE.match(ls[0])]
    some = .3 * float(np.median([p["total"] for p in pages if p and p["body"]]))
    first = next(i for i, p in enumerate(pages) if p and p["body"] and p["total"] >= some)     # 저자 소개·속표지 다음
    got = [g for g in got if _LABEL_RE.match(g[1][0]) or len(re.findall(r"[가-힣]|[A-Za-z]{2}", " ".join(g[1]))) >= 2]      # 'ud' 같은 조각
    plate = {g[0] for g in got if _LABEL_RE.match(g[1][0])}          # 본문 앞에 바로 오는 '1장' 표제 쪽
    got = [g for g in got if (g[0] >= first or g[0] in plate)           # 본문이 시작되기 전의 큰 글씨는 표지·속표지의 책 제목
           and (g[2] >= _BIG or _LABEL_RE.match(g[1][0]) or not _SPEECH_RE.search(" ".join(g[1])))]
    # 되풀이되는 줄을 먼저 뺀다 — 장 표제 쪽마다 있는 영문 제목이 큰 글씨 몫을 채워 6~9장이 통째로 빠졌다(메타인지의힘)
    seen = defaultdict(set)
    for i, ls, _ in got:
        seen[_key("".join(ls))].add(i)
    got = [g for g in got if len(seen[_key("".join(g[1]))]) < _REPEAT]
    much, count = Counter(), Counter()
    for i, ls, _ in got:
        if not _LABEL_RE.match(ls[0]):
            much[i] += sum(map(_units, ls)); count[i] += 1
    got = [g for g in got if count[g[0]] < 2 or much[g[0]] < _SHARE * pages[g[0]]["total"]]
    joined = []                      # '10장' 표지와 바로 뒤 큰 제목은 하나다
    for i, ls, r in got:
        if joined and joined[-1][0] == i and _LABEL_RE.fullmatch(joined[-1][1][-1].strip()):
            joined[-1] = (i, joined[-1][1] + ls, max(r, joined[-1][2]))
        else:
            joined.append((i, ls, r))
    if len(joined) < _MIN or max(Counter(i for i, *_ in joined).values()) > 12:
        return []
    nums = [k for k, (_, ls, _) in enumerate(joined) if re.match(r"\d{1,2}\s*[가-힣]", ls[0]) and not _LABEL_RE.match(ls[0])]
    for k in nums:                   # 번호 붙은 제목('2 인간을…'·'3 보이지…')은 같은 단계
        joined[k] = (*joined[k][:2], max(joined[j][2] for j in nums))
    top, labels = [], set()          # 같은 번호가 다시 나오면('8장 요점 정리') 그 장 아래 제목이다
    for _, ls, _ in joined:
        m = _LABEL_RE.match(ls[0])
        no = _key(m[0]) if m else ""
        top.append(bool(no) and no not in labels)
        labels.add(no)
    if any(top):
        chap = float(np.median([r for (*_, r), t in zip(joined, top) if t]))
        part = [not t and (r >= 1.8 * chap or r >= 1.3 * chap and not pages[i]["body"])      # 장보다 큰 표제 쪽 = 부
                for (i, _, r), t in zip(joined, top)]
        up = int(any(part))
        return [(i, ls, 1 if p else 1 + up if t else 2 + up) for (i, ls, _), t, p in zip(joined, top, part)]
    if not any(top):                 # 장 표지가 없는 책 — 가장 흔한 크기보다 뚜렷이 큰 것이 윗단계
        mode = float(np.median([r for *_, r in joined]))
        top = [r >= 1.25 * mode for *_, r in joined]
    deep = 2 if any(top) else 1
    return [(i, ls, 1 if t else deep) for (i, ls, _), t in zip(joined, top)]


def _mark(page: str, ls: list[str], level: int, title: str) -> str | None:
    """쪽 글에서 제목 줄(들)을 '# 제목' 한 줄로. 본문 첫 문장에 이미 붙었으면 떼어 낸다. 못 찾으면 None."""
    chars = [re.escape(c) for c in "".join(ls) if not c.isspace()]
    m = re.search(r"(?m)^[ \t]*" + r"\s*".join(chars) + r"[ \t]*", page)
    if not m:
        return None
    rest = page[m.end():].lstrip("\n")
    return page[:m.start()] + "#" * level + " " + title + ("\n" + rest if rest else "")


def apply(raws: list[str], heads: list[dict | None], entries: list[dict] | None = None,
          skip: set[int] = frozenset()) -> tuple[list[str], list[dict]]:
    """쪽 글에 제목을 표시하고 차례 항목을 만든다 → (쪽 글, 차례 항목). 아무것도 못 세우면 항목은 받은 그대로.

    entries(차례 쪽에서 읽은 항목)가 있으면 이름은 차례, 자리는 쪽 모양을 따른다: 본문에서 못 찾은 항목과 닮은
    제목은 그 항목으로, 차례에 없는 소제목은 한 단계 아래로 앞 항목 뒤에 넣는다."""
    from difflib import SequenceMatcher
    found = [h for h in outline(heads) if h[0] not in skip and not _COLOPHON_RE.search(raws[h[0]])]
    base = [dict(e) for e in entries or []]
    if not found:
        return raws, entries or []
    out, line = list(raws), lambda e: "#" * min(e["level"], 6) + " " + e["title"]
    present = {l.strip() for p in raws for l in p.split("\n") if l.startswith("#")}
    missing = [e for e in base if line(e) not in present]
    put = [(i, _key(l.lstrip("# "))) for i, p in enumerate(raws) for l in p.split("\n") if l.strip() in present]

    def twice(i: int, title: str) -> bool:
        """차례 항목이 이미 선 자리 바로 곁(앞뒤 두 쪽)의 같은 제목 — 두 번 세우지 않는다."""
        k = _key(title)
        return any(abs(i - j) <= 2 and len(p) >= 5 and (k.startswith(p) or SequenceMatcher(None, p, k).ratio() >= .85)
                   for j, p in put)

    deep = max((e["level"] for e in base), default=0) + 1
    level = lambda pat: next((e["level"] for e in base if pat.match(e["title"])), None)
    of_label, of_no = level(_LABEL_RE), level(_NO_RE)          # 차례가 놓친 장·번호 제목은 차례의 같은 꼴과 같은 단계
    new, seq = {}, 0
    for i, ls, lv in found:
        title = re.sub(r"^(\d{1,2})(?=[가-힣])", r"\1 ", " ".join(ls))      # '2인간을 탁월한' → '2 인간을'
        # 차례 순서를 거스르지 않게, 짧은 이름('서론')은 똑같을 때만 같은 항목으로 본다
        same = next((e for e in missing if base.index(e) >= seq and SequenceMatcher(
            None, _key(e["title"]), _key(title)).ratio() >= (.75 if len(_key(title)) > 4 else 1)), None)
        if not same and twice(i, title):
            continue
        kin = of_label if _LABEL_RE.match(title) and lv <= 2 else of_no if _NO_RE.match(title) else None
        e = same or {"level": (kin or min(deep, 6)) if base else lv, "title": title, "page": None}
        got = _mark(out[i], ls, e["level"], e["title"])
        if got is None:
            continue
        out[i] = got
        if same:
            seq = base.index(same)
            missing.remove(same)
        else:
            new.setdefault(line(e), []).append(e)
    if not base:
        flat = [l.strip() for p in out for l in p.split("\n") if l.strip() in new]
        got = [new[l].pop(0) for l in flat if new[l]]
        return (out, got) if len(got) >= _MIN else (raws, [])
    at = 0                            # 본문 순서대로 — 차례에 없던 소제목은 바로 앞 항목 뒤에
    for l in (l.strip() for p in out for l in p.split("\n") if l.startswith("#")):
        k = next((k for k in range(at, len(base)) if line(base[k]) == l), None)
        if k is not None:
            at = k + 1
        elif new.get(l):
            base.insert(at, new[l].pop(0)); at += 1
    return out, base
