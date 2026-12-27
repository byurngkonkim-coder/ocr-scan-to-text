"""본문과 따로 놓인 글(주석·인용·요약 상자) R-24 — 2026-12-26.

쪽 안에 작은 글씨로 끼어든 주석과 들여쓴 인용·상자 글이 아무 표시 없이 본문 문장에 이어졌다
('…기층문화를 담고 있는 책이라고 말할 수 있습니다. 하 요순시대 이후…', 인문학명강 98쪽).
글자 판독 결과의 줄 상자로 덩어리를 가려내 표처럼 본문에서 떼고(자리 표지), 마지막에 Markdown 인용(>)으로 제자리에 넣는다.

실측(150dpi): 주석 글자 폭 12.4~13.6 대 본문 15.8 · 인용 14.3 에 왼쪽 +29px · 불안세대 인용 14.9 대 15.6 에 좌우 +15px.
가르는 근거가 하나라도 모자라면 본문으로 둔다 — 잘못 떼는 것보다 섞인 채가 낫다.
"""
from __future__ import annotations

import re

import numpy as np

FIRST_NO = 201           # 표·도식(1~, 101~)과 겹치지 않는 자리 번호
_GAP = 1.25              # 덩어리 사이 간격(줄 높이 배수) — 문단 간격은 1.0 이하, 덩어리 간격은 1.3 이상
_NOTE = .88              # 본문 글자 폭 대비
_QUOTE, _QUOTE_BOTH = .93, .97    # 왼쪽만 들어감 / 좌우 모두 들어감
_INSET = .5              # 들여쓰기(줄 높이 배수)
_SHADE = 8               # 바탕 밝기 차이(0~255)
_MIN_CHARS = 40          # 인용·상자의 최소 글자 수(제목·짧은 표어 제외)
_LABEL_RE = re.compile(r"\s*(\*{1,3}|※|†|\d{1,3}\))")
NOTE, BOX = "주", "글"
MARK = "> [주] "


def _units(t: str) -> float:
    return sum(1 if "가" <= c <= "힣" or "一" <= c <= "鿿" else .3 if c in " .,'\"·:;" else .55 for c in t)


def _chars(ls) -> int:
    return sum(len(re.findall(r"[가-힣A-Za-z一-鿿]", l)) for l in ls)


def find(lines: list[str], boxes, img=None) -> list[tuple[str, list[int]]]:
    """[(주|글, 줄 번호들)] — 위에서 아래로 읽는 1단 쪽만."""
    n = len(lines)
    if n < 6 or n != len(boxes):
        return []
    b = [np.asarray(x, float) for x in boxes]
    x0, x1 = [v[:, 0].min() for v in b], [v[:, 0].max() for v in b]
    y0, y1 = [v[:, 1].min() for v in b], [v[:, 1].max() for v in b]
    h = float(np.median([d - c for c, d in zip(y0, y1)]))
    units = [_units(l) for l in lines]
    size = [(x1[i] - x0[i]) / max(units[i], 1) for i in range(n)]
    full = max(x1) - min(x0)
    wide = [i for i in range(n) if x1[i] - x0[i] >= .7 * full and units[i] >= 12]
    if len(wide) < 5 or any(y0[i + 1] < y0[i] - h for i in range(n - 1)):
        return []
    body = float(np.percentile([size[i] for i in wide], 60))
    right = float(np.median([x1[i] for i in wide]))
    normal = [x0[i] for i in wide if size[i] > .95 * body]
    left = float(np.percentile(normal, 20)) if normal else min(x0)
    shade = _shaded(img, x0, x1, y0, y1) if img is not None else [False] * n

    segs, cur = [], [0]
    for i in range(1, n):
        if y0[i] - y1[i - 1] >= _GAP * h or shade[i] != shade[i - 1]:
            segs.append(cur); cur = []
        cur.append(i)
    segs.append(cur)
    out = []
    for seg in segs:
        ls = [lines[i] for i in seg]
        # 한자를 못 읽은 줄은 글자 수가 적어 크게 보인다 — 꽉 찬 줄이 있으면 그 줄로만 잰다
        long = [size[i] for i in seg if i in wide] or [size[i] for i in seg if units[i] >= 8]
        if not long or _chars(ls) < 8:
            continue
        joined = "".join(ls)       # 한문 원문 줄은 본문이다(논어 200쪽 '子張이 問善人之道한대')
        if len(re.findall(r"[一-鿿]", joined)) > .3 * _chars(ls):
            continue
        ratio = float(np.median(long)) / body
        lead, tail = min(x0[i] for i in seg) - left, right - max(x1[i] for i in seg)
        rest = " ".join(l for i, l in enumerate(lines) if i not in seg)
        label = _LABEL_RE.match(ls[0])
        big = len(seg) >= 2 and _chars(ls) >= _MIN_CHARS and _chars(ls) >= 12 * len(seg)      # 도식 속 낱말 모음 제외
        # 원어를 작게 붙여 쓴 본문('가트너Gartner의')도 폭이 좁아 보인다 — 그런 줄만 있으면 주석으로 보지 않는다
        end = re.search(r"(원주|옮긴이|역주|편집자)\W*$", ls[-1])
        plain = end or label or any(not re.search(r"[가-힣][A-Za-z]{3,}", lines[i]) and size[i] <= _NOTE * body for i in seg if units[i] >= 8)
        if ratio <= _NOTE and plain and (lead <= _INSET * h or end) and (seg[0] > 0 or len(seg) < 4):
            out.append((NOTE, seg))
        elif (label and ratio <= 1.0 and _chars(ls) >= 12 and seg[0] > 0      # 본문 낱말에 붙은 같은 표시('ILO15)')가 증거
              and re.search(r"[가-힣A-Za-z”’'\"]" + re.escape(label[1]), rest)):
            out.append((NOTE, seg))
        elif big and (shade[seg[0]] or lead >= _INSET * h and (
                ratio <= _QUOTE or ratio <= _QUOTE_BOTH and tail >= _INSET * h)
                or img is not None and _framed(img, seg, x0, x1, y0, y1, h)):
            out.append((BOX, seg))
    return out if sum(len(s) for _, s in out) <= .7 * n else []      # 쪽이 거의 다 걸리면 기준이 틀린 것


def _shaded(img, x0, x1, y0, y1) -> list[bool]:
    """줄 바탕이 쪽 바탕과 다른가 — 색을 깐 상자."""
    g = img.mean(axis=2) if img.ndim == 3 else img
    bg = [float(np.percentile(g[int(c):int(d) + 1, int(a):int(b) + 1], 75)) if d > c and b > a else 255.
          for a, b, c, d in zip(x0, x1, y0, y1)]
    base = float(np.median(bg))
    out = [abs(v - base) > _SHADE for v in bg]
    return out if sum(out) < .6 * len(out) else [False] * len(out)


def _framed(img, seg, x0, x1, y0, y1, h) -> bool:
    """덩어리 위아래에 모두 가로줄이 있나 — 테두리 상자."""
    a, b = int(min(x0[i] for i in seg)), int(max(x1[i] for i in seg))
    g = img.mean(axis=2) if img.ndim == 3 else img

    def rule(t, u):
        band = g[max(0, int(t)):max(0, int(u)), a:b] < 200
        return band.size > 0 and bool((band.mean(axis=1) > .8).any())
    top, bot = y0[seg[0]], y1[seg[-1]]
    return rule(top - 2.5 * h, top - 1) and rule(bot + 1, bot + 2.5 * h)


def _join(a: str, b: str) -> str:
    from core import para_flow
    return a + (para_flow._glue(a, b) if re.search(r"[가-힣]$", a) and re.match(r"[가-힣]", b) else " ") + b


def paragraphs(kind: str, seg: list[int], lines, boxes) -> list[str]:
    """덩어리의 줄을 문단으로 — 줄이 오른쪽 끝에 못 미치거나 사이가 벌어지면 문단 끝."""
    b = [np.asarray(boxes[i], float) for i in seg]
    right = max(v[:, 0].max() for v in b)
    h = float(np.median([v[:, 1].max() - v[:, 1].min() for v in b]))
    out = [lines[seg[0]].strip()]
    for k in range(1, len(seg)):
        end = b[k - 1][:, 0].max() < right - 2 * h or b[k][:, 1].min() - b[k - 1][:, 1].max() > .4 * h
        t = lines[seg[k]].strip()
        out[-1:] = [out[-1], t] if end else [_join(out[-1], t)]
    return out


def lift(lines: list[str], boxes, img=None) -> tuple[list[str], list, list[tuple[str, list[str]]]]:
    """본문 줄에서 따로 놓인 글을 떼고 그 자리에 표지 줄을 둔다 → (줄, 상자, [(주|글, 문단들)])."""
    from core.figure_detector import table_token
    found = find(lines, boxes, img)
    at = {seg[0]: k for k, (_, seg) in enumerate(found)}
    gone = {i for _, seg in found for i in seg}
    out_l, out_b, blocks = [], [], []
    for i, l in enumerate(lines):
        if i in at:
            kind, seg = found[at[i]]
            out_l.append(table_token(0, FIRST_NO + len(blocks))); out_b.append(boxes[i])
            blocks.append((kind, paragraphs(kind, seg, lines, boxes)))
        elif i not in gone:
            out_l.append(l); out_b.append(boxes[i])
    return out_l, out_b, blocks


def render(kind: str, paras: list[str]) -> str:
    """Markdown 인용. 주석은 하나하나 '[주]' 를 붙인다."""
    return "\n>\n".join((MARK if kind == NOTE else "> ") + p for p in paras if p.strip())


def is_block(placeholder: str) -> bool:
    """쪽 자리표시 목록 가운데 표·도식이 아니라 따로 놓인 글인가."""
    return bool(re.match(r"\[표 2\d\d\]\n>", placeholder))


_SPLIT_RE = re.compile(r"(?m)^(?![#>|\[⟨])(.{25,}[가-힣,])\n\n((?:> \[주\] .+\n(?:>\n)?)+)\n(?=[가-힣])(.+)$")


def heal(text: str) -> str:
    """쪽 끝 주석이 문장 가운데를 갈랐으면 문장을 잇고 주석을 그 뒤로 보낸다."""
    return _SPLIT_RE.sub(lambda m: f"{_join(m[1], m[3])}\n\n{m[2].rstrip()}", text)
