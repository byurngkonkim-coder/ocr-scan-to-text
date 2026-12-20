"""도식의 [연결] 목록(출발 -> 도착 : 선 위 글자)을 글자 상자 그림으로 그린다(2026-12-19 사용자 선택 — '글자 상자 도식').

모델이 그린 선은 쪽마다 모양이 다르고 한글 폭이 안 맞아 어긋난다. 연결 정보만 받아 여기서 그리면 늘 같은 모양이고,
이미 받아 둔 도식도 다시 보내지 않고 바꿀 수 있다. 한글은 두 칸으로 센다(고정폭 글꼴 기준).
"""
from __future__ import annotations

import re
import unicodedata

_MAX = 44           # 상자 안 한 줄의 폭(한글 22자) — 넘으면 줄을 바꾼다
_SEEN = " (같은 상자)"     # 다른 자리에 그려진 상자를 가리킨다
_PAGE = 800         # Mermaid 를 위아래로 그린 폭(px 어림)이 이보다 넓으면 옆으로 그린 폭과 견준다
_BLANK_RE = re.compile(r"\(?(?:빈 ?상자|점\))")
_AXIS_RE = re.compile(r"사분면|벤 ?다이어그램|[XYxy] ?축|가로축|세로축")
_HIGH_LOW = [re.compile(rf"(?<![가-힣A-Za-z])(?:{w})(?![가-힣A-Za-z])") for w in ("높음|높다|고|High|HIGH", "낮음|낮다|저|Low|LOW")]
_WIDE = 100         # 그림 아래에 남기는 줄의 폭


def _width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _wrap(text: str) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        while _width(word) > _MAX:               # 띄어쓰기 없는 긴 글
            cut = next(i for i in range(1, len(word) + 1) if _width(word[:i]) > _MAX - 1)
            lines += [cur] if cur else []
            lines.append(word[:cut])
            word, cur = word[cut:], ""
        if cur and _width(cur) + 1 + _width(word) > _MAX:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    return lines + [cur] if cur or not lines else lines


def _key(s: str) -> str:
    return "".join(c for c in s if c.isalnum()).lower() or s.strip()


def _ends(line: str) -> list[str]:
    """화살표로 나눈 상자 이름 — 괄호 속 화살표('인보이스 (수출자 -> 수입자 청구)')는 이름의 일부다."""
    out, cur, deep = [], "", 0
    for t in re.split(r"(->|→|[()])", line):
        deep = max(0, deep + (t == "(") - (t == ")"))
        if t in ("->", "→") and not deep:
            out.append(cur.strip())
            cur = ""
        else:
            cur += t
    if deep:          # 괄호가 닫히지 않은 줄
        return [e.strip() for e in re.split(r"->|→", line)]
    return out + [cur.strip()]


def is_flow(body: list[str], links: list[str]) -> bool:
    """상자와 화살표만으로 뜻이 남는 그림인가 — 아니면 Mermaid 대신 받은 글자 도식을 둔다(2026-12-20 원본 대조).
    같은 연결이 되풀이되면 이름만 같은 다른 상자라 합치면 뜻이 바뀌고(의사결정나무·조직도), 높낮이 축이 있는 그림
    (사분면·포지셔닝)은 자리가 뜻이며, 글자 없는 상자가 많으면(빈 상자·점) 남는 내용이 없다."""
    links = [l for l in links if l.strip()]
    same = [tuple(_key(x) for x in _ends(l)) for l in links]
    if len(set(same)) < len(same):
        return False
    boxes = {x for l in links for x in _ends(l)}
    if 3 * sum(not any(c.isalnum() for c in b) or bool(_BLANK_RE.match(b)) for b in boxes) >= len(boxes):
        return False
    text, linked = "\n".join(body), "\n".join(links)
    return not (_AXIS_RE.search(text) or all(any(m not in linked for m in r.findall(text)) for r in _HIGH_LOW))


def parse(lines: list[str]) -> list[list] | None:
    """[연결] 줄들 → [출발, 도착, 선 글자, 양방향]. 연결로 읽히지 않는 줄이 있으면 None(그림으로 바꾸지 않는다)."""
    edges: dict[tuple, list] = {}
    for line in lines:
        line = re.sub(r'^\s*(?:[-*•]\s+)?`?|`?\s*$', "", line)
        if not line:
            continue
        ends = _ends(line)
        m = re.match(r'^(.+?)\s+:\s+(.+)$', ends[-1])
        label = m.group(2) if m else ""
        if m:
            ends[-1] = m.group(1)
        if len(ends) < 2 or not all(ends):
            return None
        for a, b in zip(ends, ends[1:]):
            k = (_key(a), _key(b))
            back = edges.get(k[::-1]) if k[0] != k[1] else None
            e = back or edges.get(k)
            if e is None:
                edges[k] = [a, b, label, False]
                continue
            e[3] = e[3] or back is not None
            if label and label not in e[2].split(" / "):
                e[2] = f"{e[2]} / {label}" if e[2] else label
    return list(edges.values()) or None


def draw(edges: list[list]) -> list[str]:
    """연결마다 선을 꼭 한 번 그린다. 하나로 이어지면 위→아래 상자, 갈라지면 가지(├──▶), 여럿이 한 상자로 모이면 그 위에
    모아 적는다. 이미 그린 상자는 이름만 적는다."""
    names, out_of, into = {}, {}, set()
    for a, b, label, both in edges:
        names.setdefault(_key(a), a)
        names.setdefault(_key(b), b)
        out_of.setdefault(_key(a), []).append((_key(b), label, both))
        into.add(_key(b))
    lines, shown = [], set()

    def box(node: str, has_next: bool) -> None:
        text = _wrap(names[node])
        w = max(4, *map(_width, text))
        lines.append("┌" + "─" * (w + 2) + "┐")
        lines.extend("│ " + t + " " * (w - _width(t)) + " │" for t in text)
        lines.append("└──" + ("┬" if has_next else "─") + "─" * (w - 1) + "┘")

    def branches(node: str, pre: str) -> None:
        kids = out_of.get(node, [])
        for i, (kid, label, both) in enumerate(kids):
            last = i == len(kids) - 1
            lead = pre + ("└" if last else "├") + ("◀─" if both else "─") + (f" {label} " if label else "") + "─▶ [ "
            rest = pre + (" " if last else "│") + "    "
            text, again = _wrap(names[kid]), parent.get(kid) != node or kid in shown
            hang = rest + " " * max(0, _width(lead) - _width(rest))
            for j, t in enumerate(text):
                end = j == len(text) - 1
                lines.append((lead if j == 0 else hang) + t + (" ]" + (_SEEN if again else "") if end else ""))
            if not again:
                shown.add(kid)
                branches(kid, rest)

    def nearest(node: str) -> None:
        """갈라지는 상자부터 가까운 차례로 부모를 정한다 — 여러 길로 닿는 상자를 얕은 쪽에 그려 들여쓰기가 깊어지지 않게."""
        todo = [node]
        for a in todo:
            for b, _, _ in out_of.get(a, []):
                if b not in shown and b not in parent:
                    parent[b] = a
                    todo.append(b)

    parent: dict[str, str] = {}
    roots = [n for n in names if n not in into]
    for root in [*roots, *names]:
        if root in shown:
            continue
        if lines:
            lines.append("")
        node = root
        mine = out_of.get(root, [])
        if root in roots and len(mine) == 1 and not mine[0][2]:
            goal = mine[0][0]
            if goal in shown:                    # 이미 그린 상자로 들어가는 상자 — 한 줄로
                tag = f"─ {mine[0][1]} ─▶" if mine[0][1] else "──▶"
                lines.append(f" [ {names[root]} ] {tag} [ {names[goal]} ]{_SEEN}")
                shown.add(root)
                continue
            group = [r for r in roots if r not in shown and [k for k, _, b in out_of[r]] == [goal] and not out_of[r][0][2]]
            if len(group) > 1:
                for i, r in enumerate(group):
                    label = out_of[r][0][1]
                    lead = "   " + ("├" if i else "┌") + (f"─ {label} ─ [ " if label else "── [ ")
                    text = _wrap(names[r])
                    hang = "   │" + " " * (_width(lead) - 4)
                    lines.extend((lead if j == 0 else hang) + t + (" ]" if j == len(text) - 1 else "")
                                 for j, t in enumerate(text))
                    shown.add(r)
                lines.append("   ▼")
                node = goal
        while True:
            shown.add(node)
            kids = out_of.get(node, [])
            box(node, bool(kids))
            if len(kids) != 1:
                nearest(node)
                branches(node, "   ")
                break
            kid, label, both = kids[0]
            lines.append("   " + ("▲" if both else "│") + (f" {label}" if label else ""))
            lines.append("   ▼")
            if kid in shown:
                lines.append(f" [ {names[kid]} ]{_SEEN}")
                break
            node = kid
    return lines


def mermaid(edges: list[list]) -> list[str]:
    """Mermaid 흐름도(2026-12-20 사용자 요청) — VS Code·Obsidian·위키 포털이 그림으로 보여 준다.
    위아래(TD)로 그려 넓으면 옆(LR)으로 그린 폭과 견줘 좁은 쪽을 쓴다 — 위아래로만 그리면 폭이 4,000px 까지 벌어졌다."""
    def esc(s: str) -> str:
        for a, b in (("#", "#35;"), ('"', "#quot;"), ("<", "#lt;"), (">", "#gt;"), ("`", "#96;")):
            s = s.replace(a, b)
        return " ".join(s.split())

    ids: dict[str, str] = {}

    def node(name: str) -> str:
        k = _key(name)
        if k in ids:
            return ids[k]
        ids[k] = f"n{len(ids) + 1}"
        return f'{ids[k]}["{esc(name)}"]'

    # 출발 상자부터 몇 걸음 떨어졌는지로 층을 나눠, 한 층에 상자가 많으면 옆으로 그린다
    into = {_key(b) for _, b, _, _ in edges}
    level = {_key(a): 0 for a, _, _, _ in edges if _key(a) not in into} or {_key(edges[0][0]): 0}
    for _ in edges:
        for a, b, _, _ in edges:
            if _key(a) in level:
                level.setdefault(_key(b), level[_key(a)] + 1)
    # 상자 폭은 글자 한 칸 8px + 여백(200px 에서 줄이 바뀐다), 상자 사이 50px
    rows: dict[int, dict[str, int]] = {}
    for a, b, _, _ in edges:
        for n in (a, b):
            rows.setdefault(level.get(_key(n), 0), {})[_key(n)] = min(200, 8 * _width(n)) + 110
    tags = max(min(200, 8 * _width(label)) for _, _, label, _ in edges)
    down = max(sum(r.values()) for r in rows.values())
    side = sum(max(r.values()) + tags for r in rows.values()) - tags
    out = ["flowchart " + ("LR" if _PAGE < down > side else "TD")]
    for a, b, label, both in edges:
        a = node(a)
        out.append(f"  {a} {'<-->' if both else '-->'}" + (f'|"{esc(label)}"|' if label else "") + f" {node(b)}")
    return out


def leftover(body: list[str], edges: list[list]) -> list[str]:
    """글자 도식에는 있는데 연결 목록에는 없는 줄(상자에 딸린 목록·범례) — 그림 아래에 그대로 남겨 글자를 잃지 않는다."""
    have = "\n".join(_key(x) for e in edges for x in e[:3] if x)
    keep = [l.rstrip() for l in body
            if any(_key(t) not in have for t in re.split(r'[→←↑↓↔↕⇒▶◀▲▼├└│┌┐┘┬┴┤┼─/,:()\[\]]+|->|\s{3,}', l)
                   if any(c.isalnum() for c in t))]
    out = []
    for l in keep:
        if _width(l) <= _WIDE:
            out.append(l)
            continue
        pad, cur = l[:len(l) - len(l.lstrip())], ""
        for word in l.split():
            if cur and _width(pad + cur) + 1 + _width(word) > _WIDE:
                out.append(pad + cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        out.append(pad + cur)
    return out
