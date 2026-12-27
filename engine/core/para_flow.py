"""문단 흐름 바로잡기 R-22 — 2026-12-26.

실측(최근 결과 61권): 문장 가운데서 끊긴 문단 약 950곳('구분되는 개념이' / '다.'), 800자 넘게 뭉친 문단 690개
('…하는 거예요왜 아침부터…'). 쪽을 이은 뒤 단계는 마침표만 보고 잇고 끊는데, OCR 이 마침표를 빠뜨리면 둘 다 틀린다.
판독 원문에는 답이 남아 있다 — 문단 첫 줄은 들여쓰기(공백 둘), 이어지는 줄은 앞줄이 오른쪽 끝까지 차 있다.

줄바꿈과 공백만 바꾼다. 원문의 그 자리와 앞뒤 글자가 모두 같을 때만 움직이고, 어긋나면 그대로 둔다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from core import postprocessor, punct_spacing, spacing

_TAIL, _HEAD = 5, 8              # 자리를 알아보는 글자 수(한글만) — 앞줄 끝, 뒷줄 머리
_SHORT = 0.6                     # 소제목은 그 쪽의 흔한 줄 길이의 이만큼도 안 된다
# 문장이 끝난 말 — 판독이 마침표를 놓친 줄('…있지요'). '보다·마다·에다·니까', '필요·중요' 같은 말끝은 아니다
_CLOSED = re.compile(r'(?:니다|[았었였겠했됐갔왔렀졌]다|[한된인있없같않는른란]다|[어아예해지세네군래데]요|까요|나요|가요|[하되이]다)$')
_OPEN_END = re.compile(r'(?:[은는을를이가의에와과도로며고면서지만]|[.!?…:;,])$')    # 소제목이 아니라 이어질 글이거나 끝난 문장
# 앞뒤 글과 상관없이 홀로 서는 줄 — 글머리 기호(앞 단계가 기호를 지워 보통 글처럼 보인다)와 그림 제목('그림 32.대비의 요소').
# '그림 5에서'·'그림 6> 참조' 는 본문 속 이야기다
_BULLET = re.compile(r'\s*[•●■▪◆▶]')
_CAPTION = re.compile(r'\s*[<\[(〈]?(?:그림|표|도표|사진|자료)\s*\d+(?:[-.,]\d+)?(?![-.,]?\d|[의에은는을를과와로도이가만]|부터|까지|처럼|보다|[>\])〉]?\s*참[조고])[^가-힣]{0,3}[가-힣A-Za-z@"“\']')
_LABEL = re.compile(r'[|\s]*(?:\d{1,2}\s?(?:[.)]|단계|계명)|[①-⑳])')      # 번호로 시작하는 소제목
_FULL = 0.8                      # 앞줄이 그 쪽의 흔한 줄 길이의 이만큼은 차야 이어지는 줄
_LEAD_LEN = 24                   # 장식 첫 글자·그림 옆이라 짧은 꼭지 첫 줄도 이만큼은 된다('…궁극의 지점이자 뱃사람' / '들의 길잡이')
_INDENTED_MIN = 30               # 들여쓴 줄이 이만큼은 있어야 '들여쓰지 않은 줄 = 이어지는 줄' 로 본다
_MIN_WIDTH = 25                  # 이보다 좁은 쪽(시·차례·표제)은 줄 길이로 판단하지 않는다
_LINE_END = re.compile(r'[.!?。！？…:;”"’\'\])》」』>]\s*$')
_KEEP = re.compile(r'\s*(?:#|\||<!--|\[p\.\d+\]|⟨|>|!\[)')
_HAN = re.compile(r'[가-힣]')
# 이어지는 줄의 머리 — 한글이나 작품 이름('…작품이 영화' / '<올드보이>입니다'). 그림·표 설명('<그림 2-1>')은 새 줄
_NEXT = re.compile(r'[가-힣]|[<〈《「『](?!\s*(?:그림|표|도표|도식|사진|자료|사례)\s*\d)[가-힣A-Za-z0-9][^<>〈〉《》「」『』\n]{0,40}[>〉》」』]\s?[가-힣]')


@dataclass
class Flow:
    starts: set[tuple[str, str]] = field(default_factory=set)    # (앞줄 끝, 들여쓴 줄 머리) — 문단이 바뀌는 자리
    links: set[tuple[str, str]] = field(default_factory=set)     # (앞줄 끝, 뒷줄 머리) — 문장이 이어지는 자리
    labels: dict[str, str] = field(default_factory=dict)         # 줄 머리 → 그 앞의 번호·영문('5.', 'BSC') — 나눌 때 함께 옮긴다


def _han(s: str) -> str:
    return "".join(_HAN.findall(s))


def _alnum(s: str) -> str:
    """글자와 숫자만 — 앞 단계가 부호를 바꾼다('②' → '2', '5점진적으로' → '5. 점진적으로')."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", s) if ch.isalnum())


def _ended(line: str) -> bool:
    """문장이 끝난 줄인가 — 목록에 없는 말끝('…경우다', '…인가')은 형태소로 본다."""
    if _CLOSED.search(line):
        return True
    if not spacing.is_available() or not re.search(r'[다요죠지까가니네라자]$', line):
        return False
    return spacing._get().tokenize(line[-40:])[-1].tag == "EF"


def _stands_alone(line: str, below: str, prev: str, prev_full: bool) -> bool:
    """들여쓰지 않은 짧은 줄이 앞 문단과 따로 선 줄(소제목·그림 제목·이름)인가."""
    if _BULLET.match(line) or (_CAPTION.match(line) and not re.search(r'[.!?]$', line)):
        return True
    if not below.startswith("  ") or _LINE_END.search(prev):
        return False
    if not prev_full:                # 앞줄이 줄 중간에서 끝났고 문장도 끝났으면 문단이 거기서 끝났다
        return _ended(prev)
    return bool(_CLOSED.search(prev) and (_NEXT.match(line) or _LABEL.match(line))
                and not _OPEN_END.search(line) and not _CLOSED.search(line))


def read_flow(pages: list[str]) -> Flow:
    """판독 원문(줄 잇기 전)에서 문단이 바뀌는 자리와 이어지는 자리를 읽는다."""
    flow = Flow()
    indented = sum(l.startswith("  ") for p in pages for l in p.split("\n")) >= _INDENTED_MIN
    prev, prev_full = "", False
    for page in pages:
        rows = page.split("\n")
        keep = [i for i, l in enumerate(rows) if _HAN.search(l) and not l.startswith("⟨TABLE")]
        lines = [rows[i].rstrip() for i in keep]
        wide = sorted(n for l in lines if (n := len(l.strip())) >= _MIN_WIDTH)
        width = wide[len(wide) // 2] if wide else 0      # 두 줄이 한 줄로 읽힌 쪽이 있어 가장 긴 줄 대신 가운데 값
        for i, l in zip(keep, lines):
            head, tail = _han(l)[:_HEAD], _han(prev)[-_TAIL:]
            below = "\n".join(rows[i + 1:i + 5])        # 걸러 내기 전의 다음 줄들
            if label := _alnum(_HAN.split(l, maxsplit=1)[0]):
                flow.labels[(head + _han(below))[:_HEAD]] = flow.labels[head] = label
            if (len(head) >= 2 and len(tail) >= 2 and not l.startswith("  ") and len(l.strip()) < width * _SHORT
                    and _stands_alone(l, below, prev, prev_full)):
                flow.starts |= {(tail, (head + _han(below))[:_HEAD]), (tail, head)}     # 둘째 것은 문단이 소제목에서 끝났을 때 — 마침표를 놓친 문단 끝에 소제목이 붙는다(75권 209곳)
            if len(tail) >= 2 and head:
                if l.startswith("  "):
                    if len(head) == _HEAD:
                        flow.starts.add((tail, head))
                elif ((prev_full or (indented and len(prev) >= _LEAD_LEN and len(l) >= max(40, width * _FULL)))
                        and not _LINE_END.search(prev) and (_HAN.search(prev[-1:]) or prev.endswith(","))
                        and _NEXT.match(l) and not postprocessor.is_item_start(l, frozenset())):
                    flow.links.add((tail, head))
            prev, prev_full = l.strip(), width > 0 and len(l.strip()) >= max(_MIN_WIDTH, width * _FULL)
    flow.links -= flow.starts
    return flow


def _glue(before: str, after: str) -> str:
    """낱말 가운데나 조사 앞에서 갈렸으면 붙이고, 아니면 띄운다."""
    if not spacing.is_available() or before.endswith(",") or not _HAN.match(after):
        return " "
    stem, rest = before.split()[-1], after.split()[0]
    return " " if punct_spacing._attached_len(stem, rest) == 0 else ""


def _label_at(par: str, p: int, label: str) -> int:
    """제목 앞에 붙은 번호·영문까지 물러난 자리('…집중한다 5. |파트너의' → '…집중한다 |5. 파트너의'). 다르면 그대로."""
    q, left = p, label
    while left and q > 0 and (not (c := _alnum(par[q - 1])) or left.endswith(c)):
        left = left[:len(left) - len(c)]
        q -= 1
    return q if label and not left else p


def _split(par: str, starts: dict[str, set[str]], labels: dict[str, str]) -> list[str]:
    """한 문단 안에서 원문이 문단을 바꾼 자리마다 나눈다."""
    at = [i for i, ch in enumerate(par) if _HAN.match(ch)]
    han = "".join(par[i] for i in at)
    cuts = []
    for k in range(_TAIL, len(at)):
        tails = starts.get(han[k:k + _HEAD])
        if tails and any(han[:k].endswith(t) for t in tails):
            p = _label_at(par, at[k], labels.get(han[k:k + _HEAD], ""))
            while p > at[k - 1] + 1 and par[p - 1] in "“‘\"'「『《<〈([-–—·":      # 여는 부호는 새 문단 것
                if par[p - 1] in "\"'" and not (p - 2 >= 0 and par[p - 2].isspace()):
                    break                                                       # 닫는 곧은따옴표
                p -= 1
            cuts.append(p)
    out, last = [], 0
    for p in cuts + [len(par)]:
        if part := par[last:p].strip():
            out.append(part)
        last = p
    return out


def fix_flow(text: str, flow: Flow) -> tuple[str, int, int]:
    """(본문, 나눈 수, 이은 수). 문단은 빈 줄로 갈라져 있어야 한다."""
    starts: dict[str, set[str]] = {}
    for tail, head in flow.starts:
        starts.setdefault(head, set()).add(tail)
    links: dict[str, list[str]] = {}            # 앞줄 끝 → 이어지는 줄 머리들
    for tail, head in flow.links:
        links.setdefault(tail, []).append(head)
    out: list[str] = []
    n_split = n_join = 0
    for par in text.split("\n\n"):
        if _KEEP.match(par) or "\n" in par or not _HAN.search(par):
            out.append(par)
            continue
        parts = _split(par, starts, flow.labels)
        n_split += max(0, len(parts) - 1)
        for i, part in enumerate(parts):
            before = out[-1] if out else ""
            if (i == 0 and before and "\n" not in before and not _KEEP.match(before)
                    and (_HAN.search(before[-1]) or before[-1] == ",") and _NEXT.match(part)
                    and any(_han(part).startswith(h) for h in links.get(_han(before)[-_TAIL:], ()))):
                out[-1] = before + _glue(before, part) + part
                n_join += 1
            else:
                out.append(part)
    return "\n\n".join(out), n_split, n_join
