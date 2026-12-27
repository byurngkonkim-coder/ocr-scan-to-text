"""쪽번호 없는 전자책 차례 R-20 — 2026-12-26.

toc_headings(MyOCR 와 같은 파일이라 손대지 않음)는 차례 줄 끝에 쪽번호가 있다고 보고 읽는다. 전자책 화면 PDF 의
차례에는 쪽번호가 없어, 내삶을빛내는행복잠언3000 은 '002봄의 시작 003사랑의 귀한 존재 004새 마음으로' 처럼 여러
항목을 하나로 합치고 번호를 어떤 것은 떼고 어떤 것은 남겼다(365항목 → 270항목). 다른 책은 차례 쪽이 있는데도
'차례를 찾지 못해' 로 끝났다(학당당한인문학·고수의설득법·그렇게일하면아무도모릅니다 등).

두 가지로 읽는다. 둘 다 한 줄 = 한 항목이라 줄을 합치지 않는다.
  - 번호형(serial): '001 제목' 처럼 0 을 채운 세 자리 번호가 1씩 커지는 차례. 본문은 쪽 첫 줄에서만 제목을 찾는다.
  - 제목형(titled): '차례·목차·CONTENTS' 줄이 있는 쪽과 이어지는 짧은 줄 쪽. 부·장 / 번호 절 / 나머지로 단계를 매긴다.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from core import toc_headings as th

_SERIAL_MIN = 10             # 1씩 이어진 번호가 이만큼은 있어야 번호형 차례
_TITLED_MIN = 5
_FRONT_PAGES = 40
_UNTITLED_PAGES = 15         # '차례' 글자가 없는 목록 쪽은 책 맨 앞에서만
_UNTITLED_LABELS = 3
_HINT_PAGES = 12            # 한 제목이 나오는 쪽을 이만큼까지만 견준다
_ANCHOR = "차례맞춤시작표지"
_LOGUE_RE = re.compile(r'^(?:프롤로그|에필로그|prologue|epilogue)$', re.I)
_BACK_WORD_RE = re.compile(r'^(?:에필로그|맺음말|나오며|나가며|출처|참고|주석|부록|찾아보기|색인|미주|후기|epilogue|차례|\d)', re.I)
_FRONT_WORD_RE = re.compile(r'^(?:프롤로그|머리말|서문|서론|추천|들어가|시작하|글을\s*시작|지은이|저자|한국|감사|옮긴이|책을)')
_LINE_AVG_MAX = 35           # 차례 쪽 줄 길이 평균 상한 — 본문 쪽은 60자 안팎
_LONG_LINE = 55
_BULLET_RE = re.compile(r'^\s*[-–•·▶▷►→■□◆◇○●*]+\s*')
_PART_RE = re.compile(r'^(?:part\s*(?:\d|(?:one|two|three|four|five|six|seven|eight|nine|ten)\b)|제?\s*\d+\s*부|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*부)', re.I)
_ROMAN_PART_RE = re.compile(r'^part\s*[IVXⅠ-Ⅻl]+\s*[.:]?', re.I)
_CHAPTER_RE = re.compile(r'^(?:제\s*)?\d{1,2}\s*장(?!\s*(?:에|을|의|이|은)\s|씩|짜리)|^chapter\s*\d+', re.I)
_ITEM_RE = re.compile(r'^\d{1,2}\s*[.)]\s*\D')
_BARE_RE = re.compile(r'^(?:part|chapter)\s*(?:\d+|[IVXⅠ-Ⅻl]+)\s*[.:]?$|^(?:제\s*)?\d{1,2}\s*[장부]\s*[.:]?$|^\d{1,2}\s*[.)]?$', re.I)
_FRONT_BODY = 10             # 번호 없는 앞글('저자소개')을 찾는 범위 — 차례 뒤 이만큼
_MORE_MIN = 6                # 이어지는 차례 쪽의 최소 줄 수(번호표 없을 때) — 헌사·인용문 쪽을 삼키지 않게
_ONE_SYLLABLE = set("것수할때이그저내네나너왜더안못잘및등중줄뿐법말일삶꿈길돈힘책한두세첫새큰또꼭다곧참온몸맛물불산강봄눈비집옷밥술"
                    "뜻답글벗죽편번가지만년월")
_SKIP_RE = re.compile(r'^(?:판\s*권|표\s*지)$')


def _lines(page: str) -> list[str]:
    return [l.strip() for l in page.split("\n") if l.strip()]


def _is_title_line(line: str) -> bool:
    return bool(th._TOC_TITLE_RE.match(re.sub(r"[\s.:·|<>\[\]_\-–—]", "", line)))


# ── 번호형 ───────────────────────────────────────────────────────────────────

def extract_serial(pages: list[str]) -> tuple[list[dict], list[int]]:
    """'001 제목' 차례. 번호는 앞 번호+1 인 세 글자만 인정한다 — '0352등의 노력' 은 35번 '2등의 노력',
    '1766·25를 생각하며' 는 176번 '6·25를 생각하며' 다."""
    entries: list[dict] = []
    idx: list[int] = []
    front: list[str] = []
    want = 1
    for pi, page in enumerate(pages[:_FRONT_PAGES]):
        rows, hits = _lines(page), 0
        got: list[dict] = []
        for l in rows:
            no = f"{want:03d}"
            if l.startswith(no) and re.search(r'[가-힣A-Za-z]', l[3:]):
                got.append({"level": 1, "title": f"{no} {l[3:].strip(' .·')}", "page": None, "no": no})
                want += 1
                hits += 1
            elif want == 1:
                front.append(l)
            elif got and not _SKIP_RE.match(l) and not l[:1].isdigit() and len(l) <= 20:
                got[-1]["title"] += " " + l            # 다음 줄로 넘어간 제목
        if not hits or hits < len(rows) * 0.5:
            if entries:
                break
            want, front = 1, []                        # 본문 속 '001 …' 한 줄은 차례가 아니다
            continue
        if not entries:
            entries = [{"level": 1, "title": l, "page": None} for l in front
                       if not _is_title_line(l) and len(re.findall(r'[가-힣A-Za-z]', l)) >= 2]
        entries += got
        idx.append(pi)
    nums = [e["title"] for e in entries if "no" in e]
    # 줄 끝에 쪽번호가 있는 차례('001 제목 15')는 지금까지의 해석(toc_headings)이 읽는다
    if len(nums) < _SERIAL_MIN or sum(bool(re.search(r'\D\d{1,3}$', t)) for t in nums) > len(nums) * 0.5:
        return [], []
    return entries, idx


def _same(a: str, b: str) -> bool:
    a, b = th._norm(a), th._norm(b)
    return bool(a and b) and SequenceMatcher(None, a, b, autojunk=False).ratio() >= th._MATCH_MIN


def _drop_no(line: str, e: dict) -> str:
    """'035 2등의 노력' → '2등의 노력' — 그 항목의 번호만 뗀다."""
    return line[3:].strip() if "no" in e and line.startswith(e["no"]) else line


def _broken(line: str) -> bool:
    """'사 랑의 귀한 존재' 처럼 낱말이 쪼개져 읽힌 줄 — 홀로 서지 않는 한 글자가 있다."""
    return any(len(w) == 1 and "가" <= w <= "힣" and w not in _ONE_SYLLABLE for w in line.split())


def mark_serial(pages: list[str], entries: list[dict], toc_idx: list[int], stats: dict) -> list[str]:
    """쪽 첫 줄(번호 줄 '001' 다음 줄 포함)이 차례 제목과 같으면 '# 001 제목' 으로. 앞뒤 항목을 찾았고 그 사이
    쪽 수가 빠진 항목 수와 같으면, 글자가 달라도(OCR 오독) 차례대로 그 쪽 첫 줄 앞에 제목을 세운다 — 글자가 다른 줄은
    본문일 수 있어 지우지 않는다(안티그래비티 검토 2026-12-26)."""
    out = [th.toc_page_leftover(p, entries) if i in set(toc_idx) else p for i, p in enumerate(pages)]
    heads: dict[int, tuple[int, int, str]] = {}        # 쪽 → (제목 줄 번호, 지울 번호 줄 번호 또는 -1, 제목)
    for pi in range(len(out)):
        ls = [(k, l.strip()) for k, l in enumerate(out[pi].split("\n")) if l.strip()]
        num = -1
        if ls and re.fullmatch(r'\d{1,3}', ls[0][1]) and len(ls) > 1:
            num = ls.pop(0)[0]
        if ls and len(ls[0][1]) <= 40:
            heads[pi] = (ls[0][0], num, ls[0][1])
    at: dict[int, int] = {}
    pos = 0
    for ei, e in enumerate(entries):
        bare = e["title"][3:] if "no" in e else e["title"]
        front = 0 if at or "no" in e else max(toc_idx, default=0) + _FRONT_BODY   # 앞글은 차례 바로 뒤에서만
        ahead = ei - max(at, default=ei) + 8           # 빠진 쪽·겹친 쪽을 감안한 범위
        lim = pos + ahead if at and "no" in e else front or (max(toc_idx, default=0) + _FRONT_BODY
                                                             if "no" not in e else len(out))
        hit = next((p for p in range(pos, min(lim, len(out)))
                    if p in heads and _same(_drop_no(heads[p][2], e), bare)), None)
        if hit is not None:
            at[ei], pos = hit, hit + 1
    known = sorted(at)
    for a, b in zip(known, known[1:]):
        gap = [p for p in range(at[a] + 1, at[b]) if p in heads]
        if b - a > 1 and len(gap) == b - a - 1 == at[b] - at[a] - 1:
            at.update({a + 1 + k: p for k, p in enumerate(gap)})
    for ei, p in at.items():
        e, (li, num, line) = entries[ei], heads[p]
        seen = _drop_no(line, e)
        bare = e["title"][3:].strip() if "no" in e else e["title"]
        # 글자가 같으면 띄어쓰기는 본문 큰 제목을 따른다('사랑의귀한존재' → '사랑의 귀한 존재')
        if th._norm(seen) == th._norm(bare) and seen.count(" ") >= bare.count(" ") and not _broken(seen):
            bare = seen
        e["title"] = f"{e['no']} {bare}" if "no" in e else bare
        ls = out[p].split("\n")
        ls[li] = f"\n{th._heading(e)}\n" + ("" if _same(seen, bare) else f"\n{line}")
        if num >= 0 and "no" in e and int(ls[num]) == int(e["no"]):
            ls[num] = ""
        out[p] = "\n".join(ls)
    stats.update(found=len(at), inferred=0, missing=[e["title"] for i, e in enumerate(entries) if i not in at])
    return out


# ── 제목형 ───────────────────────────────────────────────────────────────────

def _kind(line: str) -> int | None:
    if _PART_RE.match(line) or _ROMAN_PART_RE.match(line):
        return 0
    if _CHAPTER_RE.match(line):
        return 1
    return 2 if _ITEM_RE.match(line) else None


def _label(line: str) -> str:
    m = _ROMAN_PART_RE.match(line) or re.match(r'^(?:part|chapter)\s*\d+|^(?:제\s*)?\d{1,2}\s*[장부]', line, re.I)
    return re.sub(r'[\s.:제]', '', m.group()).lower() if m else ""


def _detail(line: str) -> bool:
    """절 아래 소주제를 '|' 로 이어 쓴 긴 줄('…활동|컨설팅 준비 단계의 산출물 |…') — 항목이 아니다."""
    return len(line) > 30 and bool(re.search(r'[|ㅣ]', line[4:]))      # '1|인물의 직함과…'(일러두기 번호)는 아니다


def _listish(rows: list[str]) -> bool:
    if any(l.startswith("⟨TABLE") for l in rows):
        return False
    rows = [l for l in rows if not _detail(l)]
    return (len(rows) >= 3 and sum(map(len, rows)) / len(rows) <= _LINE_AVG_MAX
            and sum(len(l) > _LONG_LINE for l in rows) <= len(rows) * 0.2)


def _prose(rows: list[str]) -> bool:
    """본문·책 소개 쪽 — '…다.' 로 끝나는 줄이 여럿이거나 쉼표로 이어진 줄이 많다."""
    ends = sum(bool(re.search(r'(?:[니한된있없이였었했]다|[다요]\.)["”’]?$', l)) for l in rows)
    return ends > max(1, len(rows) * 0.1) or sum(bool(re.search(r'[다요]\.\s*[가-힣]', l)) for l in rows) >= 2


def extract_titled(pages: list[str]) -> tuple[list[dict], list[int]]:
    """'차례' 줄이 있는 쪽부터 이어지는 목록 쪽까지. 본문 첫 쪽(이미 나온 장 번호표·첫 항목이 다시 나옴)에서 멈춘다."""
    win = pages[:_FRONT_PAGES]
    start = next((i for i, p in enumerate(win)
                  if any(_is_title_line(l) for l in _lines(p)[:4]) and _listish(_lines(p))), None)
    if start is None:                                  # '차례' 글자를 못 읽었거나 없는 책 — 앞쪽에 장 이름표가 셋 넘게 모인 목록 쪽(경량문명의탄생)
        start = next((i for i, p in enumerate(win[:_UNTITLED_PAGES]) if _listish(_lines(p)) and not _prose(_lines(p)) and len(
            {_label(l) for l in _lines(p) if _kind(l) in (0, 1) and not _BARE_RE.match(l)}) >= _UNTITLED_LABELS), None)
        untitled = start is not None
    else:
        untitled = False
    if start is None:
        return [], []
    rows: list[str] = []
    idx: list[int] = []
    labels: set[str] = set()
    part = ""
    for pi in range(start, len(win)):
        ls = [l for l in _lines(win[pi]) if not _is_title_line(l) and not _SKIP_RE.match(l)]
        if not ls:
            if pi > start and not _lines(win[pi]):
                continue
            break
        if untitled and pi == start:                   # 첫 항목 앞의 책 이름·화면 글 떼기
            ls = ls[next(i for i, l in enumerate(ls) if _kind(l) in (0, 1) or _FRONT_WORD_RE.match(l)):]
        elif untitled and _prose(ls):
            break
        here: set[str] = set()                         # 부마다 1장부터 다시 세는 차례 — 장은 어느 부의 장인지까지 본다
        for l in ls:
            if x := _label(l):
                if _kind(l) == 0:
                    part = x
                here.add(x if _kind(l) == 0 else f"{part}/{x}")
        again = here & labels
        if not here:                                   # 부 표제지('생산력의' / '3대핵심아이디어') — 앞에 나온 제목이 되풀이된다
            whole = th._norm("".join(ls))
            again = {r for r in rows if len(th._norm(r)) >= 8 and th._norm(r) in whole}
        if pi > start and (not _listish(ls) or again or (len(ls) < _MORE_MIN and not here) or (not _label(ls[0]) and any(_same(_BULLET_RE.sub("", ls[0]), r) for r in rows))):
            break
        labels |= here
        rows += ls
        idx.append(pi)
    items: list[tuple[str, int | None]] = []
    pending = ""
    for n, l in enumerate(rows):
        l = _BULLET_RE.sub("", l).strip()
        # '프롤로그' / '피할 수 없는 문명의 가벼움' — 부제까지 한 항목. 따로 두면 제목 찾기가 둘이 이어진 진짜 자리를
        # 목록으로 보고 건너뛰어 책 끝의 '프롤로그'(출처 목록)에 맞추고, 그 뒤 항목을 모두 놓친다
        if n and _LOGUE_RE.match(rows[n - 1].strip()) and items and not pending and _kind(l) is None \
                and not _FRONT_WORD_RE.match(l) and not _BACK_WORD_RE.match(l):
            items[-1] = (f"{items[-1][0]} {l}", None)
            continue
        if _detail(l):
            continue
        if re.fullmatch(r'\d{1,3}|part|chapter', l, re.I):   # 차례 쪽 자체의 쪽번호, 번호를 못 읽은 번호표
            continue
        if _BARE_RE.match(l):                          # 'PART 1.' / '왜 나를 몰라줄까'
            if pending:                                # 'PART 1' / '1장' — 앞 번호표는 그것만으로 한 항목
                items.append((pending, _kind(pending)))
            pending = l.rstrip(".:") if re.search(r'[A-Za-z장부]', l) else l
            continue
        if pending:
            l, pending = f"{pending} {l}", ""
        if len(re.findall(r'[가-힣A-Za-z]', l)) >= 2:
            items.append((l, _kind(l)))
    if len(items) < _TITLED_MIN:
        return [], []
    kinds = sorted({k for _, k in items if k is not None})
    level_of = {k: i + 1 for i, k in enumerate(kinds)}
    entries, under, stack = [], 0, []
    for title, k in items:
        if k is not None:
            lv = under = level_of[k]
        elif th._OUTER_MATTER_RE.match(re.split(r'[\s:_|]', title)[0]):
            lv, under = 1, 0
        else:
            lv = under + 1
        while stack and stack[-1] >= lv:               # 장 없이 부 바로 밑에 온 절도 한 단계만 들여쓴다
            stack.pop()
        stack.append(lv)
        entries.append({"level": len(stack), "title": title, "page": None})
    return entries, idx


def _page_hints(entries: list[dict], pages: list[str], toc_idx: list[int]) -> list[int | None]:
    """항목마다 제목과 같은 줄(두세 줄 묶음 포함)이 있는 쪽 — 차례 순서를 지키며 가장 많은 항목이 맞는 배치."""
    skip, where = set(toc_idx), {}
    for pi, page in enumerate(pages):
        if pi in skip:
            continue
        ks = [th._norm(l) for l in _lines(page)]
        for a in range(len(ks)):
            for n in (1, 2, 3):
                k = "".join(ks[a:a + n])
                if len(k) >= 3 and pi not in where.setdefault(k, []):
                    where[k].append(pi)
    best: list[tuple[int, int, int, int]] = []         # (맞은 수, 쪽, 항목, 앞 칸) — 항목 순
    for ei, e in enumerate(entries):
        keys = {th._norm(e["title"]), th._norm(th._LABEL_RE.sub("", e["title"]))}
        got = sorted({p for k in keys for p in where.get(k, [])})
        new = []
        for p in got[:_HINT_PAGES]:
            prev = max((b for b in range(len(best)) if best[b][1] <= p), key=lambda b: best[b][0], default=-1)
            new.append((1 + (best[prev][0] if prev >= 0 else 0), p, ei, prev))
        best += new
    hints: list[int | None] = [None] * len(entries)
    at = max(range(len(best)), key=lambda b: best[b][0], default=-1)
    while at >= 0:
        _, p, ei, at = best[at]
        hints[ei] = p
    return hints


def mark_titled(mark, pages: list[str], entries: list[dict], toc_idx: list[int], stats: dict) -> list[str]:
    """쪽번호 없는 차례의 제목 표시. mark(mark_headings)는 앞에서부터 하나씩 맞춰, 하나가 책 끝의 같은 글자에
    잘못 맞으면 나머지를 모두 놓친다 — 먼저 전체 순서로 어림한 쪽을 쪽번호로 넘긴다.
    맨 앞에 가짜 쪽·항목을 하나 두어 '책 쪽 = PDF 쪽' 이 처음부터 서게 한다. 어림 없이 맞춘 쪽이 더 많이 맞으면 그쪽을 쓴다."""
    plain: dict = {}
    simple = mark(pages, entries, toc_idx, plain)
    if plain["found"] == len(entries):
        stats.update(plain)
        return simple
    hints = _page_hints(entries, pages, toc_idx)
    probe = [{"level": 1, "title": _ANCHOR, "page": 0}] + [
        {**e, "page": None if h is None else h + 1} for e, h in zip(entries, hints)]
    out = mark([_ANCHOR] + pages, probe, [i + 1 for i in toc_idx], stats)
    stats["found"] -= 1
    if plain["found"] >= stats["found"]:
        stats.update(plain)
        return simple
    return out[1:]


def body_spacing(entries: list[dict], pages: list[str], toc_idx: list[int]) -> None:
    """차례 줄이 붙어 읽혔으면('세상에맨얼굴로당당히') 본문 쪽 첫머리의 같은 글자 줄에서 띄어쓰기를 가져온다.
    공백만 바뀐다 — 글자가 하나라도 다르면 그대로 둔다."""
    seen: dict[str, str] = {}
    for i, p in enumerate(pages):
        if i in set(toc_idx):
            continue
        for l in _lines(p)[:4]:
            key = re.sub(r'\s+', '', l)
            if len(l) <= 60 and not _broken(l) and l.count(" ") > seen.get(key, "").count(" "):
                seen[key] = l
    for e in entries:
        m = re.match(r'^(?:\d{1,2}\s*[.)]\s*|(?:제\s*)?\d{1,2}\s*[장부]\s*|(?:part|chapter)\s*\d+\s*[.:]?\s*)?', e["title"], re.I)
        label, bare = m.group(), e["title"][m.end():]
        for lab, t in (("", e["title"]), (label, bare)):
            got = seen.get(re.sub(r'\s+', '', t))
            if got and got.count(" ") > t.count(" "):
                e["title"] = (lab.strip() + " " + got).strip()
                break


_TIDY_RES = (
    re.compile(r'^(0\d)(?=[가-힣])'),                                                   # '01자본주의' → '01 자본주의'
    # '1예상하지' → '1 예상하지' ('1인 기업'·'5가지 비결'·'4차 산업' 은 세는 말)
    re.compile(r'^(\d{1,2})(?=[가-힣]{2})(?!인|가지|차|년|월|일|주|시간|분|초|명|개|번|살|세|퍼|원|달러|[십백천만억조]|배|권|장|절|쪽|단계|회|위|층|곳|대|등|호|막|부|강|편|도|의|은|는|이|가|을|를)'),
    re.compile(r'^(\d{1,2}\.)(?=[^\s\d.])'),                                        # '1.나는' → '1. 나는'
    # '1장그들은' → '1장 그들은' ('3장의 사진'·'10장짜리' 는 세는 말)
    re.compile(r'^((?:제\s*)?\d{1,2}\s*[장부])(?=[가-힣A-Za-z])(?!의|을|에|씩|짜리)'),
    re.compile(r'^((?:part|chapter)\s*\d{1,2}\.?)(?=[가-힣])', re.I),                 # 'chapter 1인문정신은'
    re.compile(r'^(머리말|맺음말|프롤로그|에필로그)(?=[가-힣])(?![은는을를의에과와이가도만]\s)'),
)


def tidy_titles(entries: list[dict]) -> None:
    """번호표 뒤를 한 칸으로 통일한다 — 공백만 바꾼다."""
    for e in entries:
        for rx in _TIDY_RES:
            e["title"] = rx.sub(r'\1 ', e["title"])


def good_enough(stats: dict, entries: list[dict]) -> bool:
    """제목형은 본문에서 셋 이상, 그리고 항목의 35% 이상 찾았을 때만 쓴다 — 아니면 지금까지처럼 장 번호표로
    추정한다. 깨진 만화 쪽 아홉 쪽을 차례로 읽은 책(논어로망한조직한비자로살린다)이 31%, 제대로 읽은 책은 36%부터였다."""
    return stats.get("found", 0) >= max(3, 0.35 * len(entries))
