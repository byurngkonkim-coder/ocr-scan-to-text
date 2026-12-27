"""MD 일괄 개선 도구 — AI 교정(글자가 든 책): 표가 풀렸거나 줄이 빠진 쪽만 Antigravity 앱에 묻는다.

AI 는 PDF 글의 줄 번호만 고른다 — 어느 줄이 표의 어느 칸인지, 빠진 줄 가운데 어느 것이 본문인지. 표와 문단은 프로그램이 PDF 의
글자로 만들므로 AI 가 지어낸 글이 들어가지 않는다. 답이 줄을 빠뜨리거나 두 번 쓰면 그 표는 버린다.
그 쪽의 글 전체가 Antigravity(구글)로 나간다. 사용자가 'AI 교정' 을 눌렀을 때만 쓴다.
"""
from __future__ import annotations

import json
import re
from collections import Counter

import md_ask as ma
import md_proof as mp
import md_remake as mr
from md_check import MARK_RE

ASK_CHARS = 12000       # 한 질문에 담는 글자(윈도 명령줄 한계 32,767자)
MANY = .2               # 짧은 줄이 많은 쪽이 책의 이 몫을 넘으면 표가 아니라 그 책의 짜임(시·명언)이다

_PROMPT = """한국어 책 PDF 에서 꺼낸 쪽 글이다. 줄마다 번호가 있다. 글을 고치거나 쓰지 말고 줄 번호로만 답한다.

쪽마다 두 가지를 본다.
1. "본문": ★ 가 붙은 줄은 정리하다 빠진 줄이다. 그 가운데 책의 본문·인용·시·대사·그림 설명인 줄 번호를 고른다. 머리글·꼬리글·쪽번호·차례·출판 정보·광고·깨진 글자는 고르지 않는다. 모르겠으면 고르지 않는다.
2. "표": 쪽에 줄과 칸으로 된 표가 있으면 행마다 칸의 줄 번호를 적는다. 표가 없으면 [].
   - 첫 행은 표의 머리 행이다. 빈칸은 [] 로 적고 모든 행의 칸 수를 같게 한다.
   - 한 칸의 글이 여러 줄이면 [7, 8] 처럼 모두 적는다.
   - 표의 첫 줄부터 마지막 줄까지 모든 줄을 꼭 한 번씩 쓴다. 표 제목은 표에 넣지 않는다.
   - 한 줄에 두 칸의 글이 섞여 있거나, 차례·시·대화·목록이면 [] 로 둔다. 표가 둘이면 큰 것 하나만 적는다.

JSON 배열 하나만 출력한다. 설명·코드블록 없음. 모든 쪽을 빠짐없이 넣는다.
예: [{"쪽": 1, "본문": [4, 5], "표": []}, {"쪽": 2, "본문": [], "표": [[[], [2], [3]], [[4], [5], [6, 7]]]}]

"""


def _parts(md: str) -> tuple[list[str], dict[int, int]]:
    parts = re.split(r'(?m)^(?=\[p\.\d+\]$)', md)
    return parts, {int(m[1]): i for i, x in enumerate(parts) if (m := MARK_RE.match(x))}


def _table(text: str) -> bool:
    return bool(re.search(r'(?m)^\|', text))


def problems(md: str, pages, old: str = "") -> list[dict]:
    """물어볼 쪽 — [{쪽, 줄, 빠진(줄 번호 1부터)}]. 첫 제목보다 앞의 쪽(표지·차례)은 보지 않는다."""
    parts, at = _parts(md)
    was, was_at = _parts(old)
    first = min((n for n, i in at.items() if re.search(r'(?m)^#{1,6} \S', parts[i])), default=1)
    out, short = [], []
    for p in pages:
        n, lines = p.page_num, [l.strip() for l in (p.raw_text or "").splitlines() if l.strip()]
        if n < first or n not in at or not lines:
            continue
        i = at[n]
        near = mr._grams(mr._all("".join(parts[max(1, i - 1):i + 2])))
        lost = [k for k, l in enumerate(lines, 1) if len(mr._LETTER_RE.findall(l)) >= 6 and "TABLE:" not in l
                and (g := mr._grams(mr._all(l))) and sum(x in near for x in g) < len(g) * .5]
        item = {"쪽": n, "줄": lines, "빠진": lost}
        if not _table(parts[i]):
            if n in was_at and _table(was[was_at[n]]) or any("표 감지됨" in f for f in p.figures or []):
                out.append(item)
                continue
            if len(lines) >= 12 and sum(len(mr._all(l)) <= 6 for l in lines) >= len(lines) * .45:
                short.append(item)
                continue
        if lost:
            out.append(item)
    keep = short if len(short) <= max(3, len(at) * MANY) else [x for x in short if x["빠진"]]
    return sorted(out + keep, key=lambda x: x["쪽"])


def prompt(items: list[dict]) -> str:
    return _PROMPT + "\n\n".join(f"== 쪽 {k} ==\n" + "\n".join(f"{i}{'★' if i in x['빠진'] else ''} {l}" for i, l in enumerate(x["줄"], 1))
                                 for k, x in enumerate(items, 1))


def packs(items: list) -> list[list]:
    """(책, 쪽) 들을 한 질문씩 — 여러 책을 섞어 채운다."""
    out, size = [], ASK_CHARS
    for it in items:
        need = sum(len(l) + 5 for l in it[1]["줄"]) + 15
        if size + need > ASK_CHARS:
            out.append([])
            size = 0
        out[-1].append(it)
        size += need
    return out


def answers(reply: str, items: list[dict]) -> list[dict]:
    """답 → 쪽마다 {본문, 표}. 묻지 않은 줄이 있거나 쪽이 빠졌으면 믿지 않는다."""
    try:
        got = {int(x["쪽"]): x for x in json.loads(reply[reply.index("["):reply.rindex("]") + 1])}
        out = [{"본문": [int(n) for n in got[k]["본문"]], "표": [[[int(n) for n in c] for c in row] for row in got[k]["표"]]}
               for k in range(1, len(items) + 1)]
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("AI 답을 읽을 수 없음") from None
    for a, x in zip(out, items):
        a["본문"] = sorted(set(a["본문"]) & set(x["빠진"]))
    return out


def ask(items: list[dict]) -> list[dict]:
    """답이 이상하면 한 번만 더 묻는다."""
    try:
        return answers(ma._talk(prompt(items)), items)
    except RuntimeError:
        return answers(ma._talk(prompt(items)), items)


def _join(lines: list[str]) -> str:
    """줄을 이어 붙인다 — 낱말 가운데서 바뀐 줄은 붙이고 나머지는 띄운다."""
    out = lines[0] if lines else ""
    for l in lines[1:]:
        hangul = re.match(r'[가-힣]', l) and re.search(r'[가-힣]$', out)
        out += ("" if hangul and mp.available() and not mp.wants_space(out[-14:], l[:16]) else " ") + l
    return out


def _put_table(text: str, lines: list[str], rows: list[list[list[int]]]) -> str | None:
    """쪽 글에서 풀린 표 자리를 표로 바꾼다. 줄이 빠지거나 겹치거나, 그 자리에 표에 없는 글이 있으면 None."""
    used = sorted(n for row in rows for c in row for n in c)
    if len(rows) < 2 or len({len(r) for r in rows}) != 1 or not 2 <= len(rows[0]) <= 8 \
            or not used or used[0] < 1 or used[-1] > len(lines) or used != list(range(used[0], used[-1] + 1)):
        return None
    spots = [i for i, c in enumerate(text) if mr._all(c)]
    s = "".join(mr._all(text[i])[0] for i in spots)
    start, end = 0, len(s)
    for l in reversed(lines[:used[0] - 1]):
        if len(k := mr._all(l)) >= 4 and (q := s.find(k)) >= 0:
            start = q + len(k)
            break
    for l in lines[used[-1]:]:
        if len(k := mr._all(l)) >= 4 and (q := s.find(k, start)) >= 0:
            end = q
            break
    has = Counter("".join(mr._all(l) for l in lines[used[0] - 1:used[-1]]))
    if start >= end or sum((Counter(s[start:end]) - has).values()) > (end - start) * .02:
        return None
    a = spots[start - 1] + 1 if start else 0
    b = spots[end] if end < len(s) else len(text)
    while start and a < b and not text[a].isspace():
        a += 1
    while end < len(s) and b > a and not text[b - 1].isspace():
        b -= 1
    if re.search(r'(?m)^#|<!--', text[a:b]):
        return None
    cell = lambda c: _join([lines[n - 1] for n in c]).replace("|", "&#124;")
    table = ["| " + " | ".join(map(cell, r)) + " |" for r in rows]
    table.insert(1, "|" + "---|" * len(rows[0]))
    return text[:a].rstrip() + "\n\n" + "\n".join(table) + "\n\n" + text[b:].lstrip()


def _put_lines(text: str, lines: list[str], picks: list[int]) -> str:
    """빠진 줄을 PDF 에서 바로 앞에 있던 줄의 문단 뒤에 넣는다. 앞 줄이 없으면 쪽 맨 앞."""
    groups: list[list[int]] = []
    for n in picks:
        if groups and groups[-1][-1] == n - 1:
            groups[-1].append(n)
        else:
            groups.append([n])
    for g in groups:
        paras = re.split(r'(\n\s*\n)', text.strip("\n"))
        new = _join([lines[n - 1] for n in g])
        for l in reversed(lines[:g[0] - 1]):
            k = mr._all(l)
            spot = next((q for q in range(len(paras) - 1, -1, -1) if len(k) >= 4 and k[-12:] in mr._all(paras[q])), None)
            if spot is not None:
                paras[spot] += "\n\n" + new
                break
        else:
            paras.insert(0, new + "\n\n")
        text = "".join(paras) + "\n\n"
    return text


def repair(md: str, items: list[dict], got: list[dict]) -> tuple[str, list[dict]]:
    """→ (고친 MD, 고친 것 [{쪽, 종류, 지금, 판독}])."""
    parts, at = _parts(md)
    done = []
    for x, a in zip(items, got):
        i = at[x["쪽"]]
        mark, _, text = parts[i].partition("\n")
        in_table: set[int] = set()
        if a["표"] and not _table(text) and (new := _put_table(text, x["줄"], a["표"])):
            text, in_table = new, {n for r in a["표"] for c in r for n in c}
            done.append({"쪽": x["쪽"], "종류": "표", "지금": "풀린 글", "판독": f"{len(a['표'])}행 {len(a['표'][0])}칸"})
        if picks := [n for n in a["본문"] if n not in in_table]:
            text = _put_lines(text, x["줄"], picks)
            done += [{"쪽": x["쪽"], "종류": "빠진 줄", "지금": "", "판독": x["줄"][n - 1]} for n in picks]
        parts[i] = mark + "\n" + text
    return re.sub(r'\n{3,}', '\n\n', "".join(parts)), done
