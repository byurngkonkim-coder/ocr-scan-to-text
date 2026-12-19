"""표·도식 보강 — 표·도식이 있는 쪽만 다시 받은 글로 결과 MD 의 그 쪽 구간을 바꿔 넣는다
(intent 2026-12-12-표도식보강). 쪽을 보내고 받는 일은 tools/agy_enrich.py(Antigravity)가 한다(2026-12-19 일원화).

현재 엔진은 표 행의 59% 만 칸을 나누고 도식은 글자 순서가 섞이며 화살표 연결이 없다(무역실무 16쪽 실측).
쪽 그림과 1차가 읽은 글자를 함께 보내면 표는 병합 칸까지, 도식은 글자 도식(→ ↓ ├─)으로 돌아온다.

  대상 쪽  = 쪽 원문 파일에서 표·그림 감지 기록(figures)이나 그림·표 제목 줄이 있는 쪽 — PDF 를 다시 훑지 않는다
  바꾸는 곳 = 쪽 표지 [p.N] 부터 다음 표지 앞까지. 대상이 아닌 쪽은 글자 그대로 둔다
  보관     = 02_결과/_재처리/_표도식/{결과이름}.json — 재처리·다시 만들기 뒤에는 이 보관분만으로 다시 끼운다(요금 0)

쪽 그림 전체(본문 포함)가 구글로 나간다 — 일괄 처리(로컬 전용)에 넣지 않고 사용자가 따로 실행하는 단계다.
조용한 실패 방지: 글자 분량·읽은 글자와의 일치를 검사해 불합격이면 그 쪽은 고치지 않는다.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import time
from collections import Counter
from pathlib import Path

from core import config, diagram_box, page_store, storage_manager

BACKUP_ROOT = Path(__file__).resolve().parent.parent.parent / "_백업"
INPUT_DIR = Path(__file__).resolve().parent.parent.parent / "01_입력"
CACHE_DIR: Path | None = None    # 보관 폴더를 따로 정할 때(02_결과 밖의 책) — cache_path 참고
_MARK_RE = re.compile(r'^\[p\.(\d+)\]\n', re.M)
_STAMP_RE = re.compile(r'^\d{8}_\d{6}_')
_KEEP_RE = re.compile(r'[0-9A-Za-z가-힣]')
_SENT_END_RE = re.compile(r'[.!?…。！？]["”’\'」』)\]》]*')
_HEADING_RE = re.compile(r'^(#{1,6}) +(.+?)\s*$')
_TOKEN_RE = re.compile(r'⟨TABLE:[^⟩]*⟩')
_TABLE_CH_RE = re.compile(r'[|<]')          # Markdown 표·HTML 표 줄에만 나오는 글자
_ANCHOR, _ANCHOR_MIN, _ANCHOR_STEP, _ANCHOR_SPAN = 24, 12, 20, 200     # page_marks 와 같은 값
_DPI_MIN = 200
_APPLIED_MIN = 0.6    # 받은 글의 줄 가운데 구간에 글자 그대로 있는 몫 — 이만큼이면 이미 끼운 쪽
_LEN_MIN = 0.6        # 응답 글자 수 ÷ 읽은 글자 수 하한
_LEN_MAX = 2.5        # 상한 — 넘으면 지어낸 글 의심
_MATCH_MIN = 0.6      # 읽은 글자의 두 글자 묶음 중 응답에 든 몫 하한 — 정답 세트 실측: 같은 쪽 0.79~0.99,
                      # 다른 쪽 응답은 최대 0.39(낱글자로 재면 다른 쪽도 0.82 까지 나와 가르지 못한다)


# ── 대상·경로 ────────────────────────────────────────────────────────────────

# 감지가 놓친 표 쪽 — 표·그림 제목 줄('●배당금 지급 성향' '<표 1>…' '<그림1>…')
_CAPTION_RE = re.compile(r'^\s*(?:[●•■◆▶]\s*\S[^.!?。]{2,34}|[<〈\[]\s*(?:그림|표|도표)\s*\d+\s*[>〉\]].*)$')
# 장 번호가 붙은 그림 제목('그림 3-15 경영실적…' '[그림 4-1]…' '<도표2-11 …>') — 감지가 도식을 놓친 쪽 746곳 실측(2026-12-19).
# '그림 19-2에서 …'·'[그림 6-10] 참조'·'… 그래프이다.' 같은 본문 문장은 제목이 아니다
_FIG_TITLE_RE = re.compile(
    # ?+ ++ *+ — 되짚지 않게(되짚으면 '19-2에서' 를 '19' 로 끊어 아래 금지 조건을 빠져나간다)
    r'^\s*[<〈《\[【(]?\s*(?:그림|도표|도식|표)\s*\d++(?:\s*[-–.]\s*\d++)*+(?:\s*[>〉》\]】)])?+'
    r'(?!(?:에서|에|은|는|이|가|을|를|의|과|와|로)(?:\s|[가-힣]+\s))(?!\s*(?:참조|같은|처럼|및|에서|은 |는 ))'
    r'\s*[.:]?\s*[^\s.:][^\n]{1,50}$')
_NUM_LINES_MIN = 8      # 짧은 숫자 줄이 이만큼 몰린 쪽(표 칸이 줄마다 갈라져 읽힌 쪽)


def _looks_like_figure(text: str) -> bool:
    lines = [l for l in (text or "").split("\n") if l.strip()]
    if any(_CAPTION_RE.match(l) or (_FIG_TITLE_RE.match(l) and not re.search(r'다[.)]?\s*$', l)) for l in lines):
        return True
    return sum(1 for l in lines if len(l) < 30 and len(re.findall(r'\d', l)) >= 3) >= _NUM_LINES_MIN


def targets(pages) -> list[int]:
    """표·그림 감지 기록이 있는 쪽 + 감지가 놓쳤지만 글로 보아 표·그림이 있는 쪽(제목 줄·숫자 줄 몰림).
    숫자로경영하라 1·2·3(2026-12-13): 표 쪽 28곳 중 24곳을 감지가 놓쳤다."""
    return [p.page_num for p in pages if not p.is_blank
            and (p.figures or _looks_like_figure(p.corrected_text or p.raw_text))]


def cache_path(md_path: Path | str) -> Path:
    """기본은 결과 옆 _재처리/_표도식. CACHE_DIR 을 정하면 그곳 — 02_결과 밖의 책(F:\\…\\00_MD재처리)을
    보강할 때 남의 폴더에 보관 폴더를 만들지 않고, 02_결과 에서 받아 둔 같은 책의 쪽도 다시 쓴다."""
    md_path = Path(md_path)
    return (CACHE_DIR or md_path.parent / "_재처리" / "_표도식") / f"{md_path.stem}.json"


def find_pdf(md_path: Path, meta: dict) -> Path | None:
    """결과 → 원본 PDF. 쪽 원문 파일에 적힌 원본 이름을 입력 폴더(② 탭에서 바꾼 폴더 먼저)에서 찾고,
    없으면 결과 폴더의 위 폴더와 그 하위 폴더(F:\\책장\\00_MD재처리\\X.md → F:\\책장\\…\\X.pdf)."""
    name = meta.get("source") or _STAMP_RE.sub("", Path(md_path).stem) + ".pdf"
    for folder in (config.get("batch_input_dir"), INPUT_DIR):
        if folder and (Path(folder) / name).is_file():
            return Path(folder) / name
    up = Path(md_path).parent.parent
    for p in (up / name, *up.glob(f"*/{glob.escape(name)}")):
        if p.is_file():
            return p
    for h in storage_manager.load_history():      # 원본 보관을 켜고 처리한 책
        up = h.get("upload_path")
        if h.get("original_name") == name and up and Path(up).is_file():
            return Path(up)
    return None


def _render(pdf: Path, page_num: int):
    from core import pdf_splitter
    dpi = max(config.get_default_dpi(), _DPI_MIN)
    return next(iter(pdf_splitter.iter_pdf_pages(pdf, dpi=dpi, first_page=page_num, last_page=page_num)))


def page_count(pdf: Path) -> int:
    from core import pdf_splitter
    return pdf_splitter.count_pages(pdf)


def _load(md_path: Path):
    """→ (쪽들, 머리, 건너뛸 사유)."""
    page_file = storage_manager.page_file_path(md_path)
    if not page_file.exists():
        return [], {}, "쪽 원문 파일 없음(2026-11-10 전에 처리한 결과)"
    try:
        pages, meta = page_store.load(page_file)
    except ValueError as e:
        return [], {}, str(e)
    return pages, meta, ""


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def _read_cache(md_path: Path) -> dict:
    """제 보관분 + 같은 책(이름 앞 시각만 다른 결과)이 이미 받은 쪽 — 같은 PDF 같은 쪽이라 다시 보내지 않는다.
    실패 기록은 빌려 오지 않는다(다시 시도할 수 있게)."""
    p = cache_path(md_path)
    book = _STAMP_RE.sub("", p.stem)
    got = {}
    for q in p.parent.glob(f"*{glob.escape(book)}.json") if p.parent.is_dir() else ():
        if q != p and _STAMP_RE.sub("", q.stem) == book:
            got.update({n: v for n, v in _read_json(q).items() if v.get("md")})
    got.update(_read_json(p))
    return got


def _write_cache(md_path: Path, cache: dict) -> None:
    p = cache_path(md_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _replace(p, json.dumps(cache, ensure_ascii=False, indent=1))


def _replace(dst: Path, text: str) -> None:
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dst)


# ── 응답 검사 ────────────────────────────────────────────────────

def _norm(s: str) -> str:
    return "".join(_KEEP_RE.findall(s))


def _nmap(s: str) -> tuple[str, list[int]]:
    idx = [i for i, c in enumerate(s) if _KEEP_RE.match(c)]
    return "".join(s[i] for i in idx), idx


def _share(want: str, got: str) -> float:
    """want 의 두 글자 묶음 중 got 에도 있는 몫(순서 무관). 둘 다 _norm 한 글."""
    a, b = (Counter(s[i:i + 2] for i in range(len(s) - 1)) for s in (want, got))
    return sum((a & b).values()) / max(1, sum(a.values()))


def hints_of(page) -> str:
    """Antigravity 에 함께 보내는 '읽은 글자' — 판독 원문과 감지한 표."""
    return _TOKEN_RE.sub("", "\n".join([page.raw_text, *page.figures])).strip()


def check(text: str, hints: str) -> str:
    """응답이 이 쪽을 옮긴 글인가 — 문제없으면 '', 아니면 사유."""
    got, want = _norm(text), _norm(hints)
    if not want:
        return "" if got else "응답 글자 없음"
    if len(got) < _LEN_MIN * len(want):
        return f"글자 부족(응답 {len(got)}자 / 읽은 글자 {len(want)}자)"
    if len(got) > _LEN_MAX * len(want) + 400:
        return f"글자 과다(응답 {len(got)}자 / 읽은 글자 {len(want)}자) — 지어낸 글 의심"
    share = _share(want, got)
    if share < _MATCH_MIN:
        return f"읽은 글자와 다름(같은 글자 {share:.0%})"
    return ""


def _unfence(text: str) -> str:
    text = text.strip()
    m = re.match(r'^```[a-zA-Z]*\n(.*)\n```$', text, re.S)
    return (m.group(1) if m else text).strip()


# ── 쪽 구간 바꿔 넣기 ────────────────────────────────────────────────────────

def _straddle(seg: str, after: str, raw_next: str) -> tuple[int, int] | None:
    """구간 seg 의 마지막 줄 안에서 다음 쪽이 시작하는 자리. 쪽이 문장 중간에서 바뀌면 표지는 그 문장 뒤에 서므로
    (page_marks), 걸친 문장은 통째로 앞 구간 끝에 있다. → (걸친 문장 시작, 다음 쪽 시작) — seg 안의 자리. 없으면 None."""
    body = seg.rstrip()
    ls = body.rfind("\n") + 1
    last = body[ls:]
    ln, li = _nmap(last)
    t = _norm(raw_next)
    if len(t) < _ANCHOR_MIN or not ln:
        return None
    cn = ln + _norm(after[:600])
    k = min(_ANCHOR, len(t))
    # 긴 닻부터, 안 맞으면 짧은 닻으로 — 쪽 첫머리 바로 뒤에 표 글자가 있으면 정제본과 판독 원문이 금방 갈린다
    tries = [(off, k) for off in range(0, min(len(t) - k, _ANCHOR_SPAN) + 1, _ANCHOR_STEP)] + [(0, _ANCHOR_MIN)]
    for off, k in tries:
        i = cn.find(t[off:off + k])
        if i >= 0:
            # 닻에서 거꾸로 맞는 데까지만 다음 쪽 글이다 — 정제가 쪽 첫머리('3-7강' 같은 번호표)를 지웠으면
            # i - off 는 앞 쪽 글자를 그만큼 먹는다(실물: '110,000 분할선적' 이 '000 분할선적' 으로 잘림)
            back = 0
            while back < min(off, i) and cn[i - 1 - back] == t[off - 1 - back]:
                back += 1
            s = i - back
            if not 0 <= s < len(ln):      # 0 = 마지막 줄이 통째로 다음 쪽 글(한 번 보강한 뒤의 모양)
                return None
            p = li[s]
            ends = [m.end() for m in _SENT_END_RE.finditer(last, 0, p)]
            start = ends[-1] if ends else 0
            while start < p and last[start].isspace():
                start += 1
            return ls + start, ls + p
    return None


def _finish(new: str, old: str, page_num: int) -> str:
    """받은 쪽 글을 결과에 맞춘다 — 제목 줄은 옛 결과(차례로 세운 제목)를 따르고 받은 글에 새로 붙은 제목은
    굵은 글씨로 낮춘다(차례 구조를 흔들지 않게). 도식 아래에 원본 쪽 번호를 적는다(원본 그림을 싣지 않으므로)."""
    heads = {_norm(m.group(2)): l for l in old.split("\n") if (m := _HEADING_RE.match(l))}
    out, in_edges, in_box = [], False, False
    for line in new.split("\n"):
        bare = re.sub(r'^#{1,6} +|^\*\*(.+)\*\*$', r'\1', line.strip())
        key = _norm(bare)
        if key and key in heads and len(bare) < 120:
            line = heads.pop(key)
        elif (m := _HEADING_RE.match(line)):
            line = f"**{m.group(2)}**"
        if in_edges and not line.strip():
            out.append(f"(도식 원본: PDF {page_num}쪽)")
            in_edges = False
        if line.strip() == "[연결]":
            in_edges = True
        out.append(line)
        if line == "```text":
            in_box = True
        elif in_box and line == "```":
            out.append(f"(도식 원본: PDF {page_num}쪽)")
            in_box = False
    if in_edges:
        out.append(f"(도식 원본: PDF {page_num}쪽)")
    text = "\n".join(out).strip()
    lost = [l for k, l in heads.items() if k not in _norm(text)]      # 옛 제목이 응답에 아예 없으면 앞에 둔다
    return "\n\n".join([*lost, text]) if lost else text


def fence_diagrams(text: str) -> str:
    """[도식]·[연결] 을 글자 상자 그림(core.diagram_box)으로 바꿔 코드 상자(```text)에 넣는다 — 그냥 두면 MD 보기 화면이
    줄바꿈과 들여쓰기를 없애 한 문단으로 뭉개진다(2026-12-19 신고). 연결을 읽지 못한 도식은 받은 글자 도식 그대로 넣는다.
    이미 코드 상자에 든 도식은 두므로 여러 번 돌려도 같다."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        out.append(lines[i])
        i += 1
        if lines[i - 1].strip() != "[도식]":
            continue
        start = i
        while start < len(lines) and not lines[start].strip():
            start += 1
        if start == len(lines) or lines[start].startswith("```"):
            continue
        end = edges = None
        for j in range(start, len(lines)):
            t = lines[j].strip()
            if t == "[도식]" or t.startswith(("[p.", "(도식 원본", "#")):
                end = j if edges is not None else None
                break
            if t == "[연결]":
                edges = j
            elif edges is not None and not t and j > edges + 1:
                end = j
                break
        else:
            end = len(lines) if edges is not None else None
        if end is None:          # [연결] 이 없는 도식 — 첫 빈 줄까지
            end = next((j for j in range(start, len(lines))
                        if not lines[j].strip() or lines[j].startswith(("[p.", "(도식 원본"))), len(lines))
        body = lines[start:end]
        if edges is not None and (links := diagram_box.parse(lines[edges + 1:end])):
            rest = diagram_box.leftover(lines[start:edges], links)
            body = diagram_box.draw(links) + (["", *rest] if rest else [])
        while body and not body[-1].strip():
            body.pop()
        out += ["```text", *body, "```"]
        i = end
    return "\n".join(out)


def _table_lines(figures) -> list[str]:
    """감지 기록의 표(Markdown) 줄 — 구분선('| --- |')처럼 글자가 없는 줄은 뺀다. _norm 한 글."""
    return [n for f in figures or [] for l in str(f).split("\n")
            if l.lstrip().startswith("|") and len(n := _norm(l)) >= 4]


def _page_top_before_mark(prev: str, own: list[str], prev_own: list[str], new: str) -> int | None:
    """앞 구간 prev 안에서 이 쪽 글이 시작하는 줄의 자리. 쪽 맨 위 표는 옛 결과에서 쪽 표지 앞에 놓이므로
    (표 자리표시가 쪽 첫 글자보다 앞), 이 쪽 표의 첫 줄부터 구간 끝까지가 이 쪽 글이다. 받은 글 new 에
    그 글이 들어 있을 때만 자리를 돌려준다. 앞 쪽 자기 표에도 있는 줄(표 머리 반복)은 근거로 쓰지 않는다."""
    first = next((n for n in own if n not in set(prev_own)), None)
    if not first:
        return None
    at, hit = 0, None
    for line in prev.split("\n"):
        if _norm(line) == first:
            hit = at
        at += len(line) + 1
    if hit is None or _share(_norm(prev[hit:]), _norm(new)) < _MATCH_MIN:
        return None
    return hit


def splice(text: str, new_pages: dict[int, str], raw: dict[int, str],
           figs: dict[int, list[str]] | None = None) -> tuple[str, dict]:
    """결과 글의 쪽 구간을 new_pages 의 글로 바꾼다. raw: {쪽번호: 판독 원문} — 쪽 경계 문장을 가르는 데 쓴다.
    figs: {쪽번호: 감지 기록} — 쪽 표지 앞에 놓인 쪽 맨 위 표를 찾는 데 쓴다(없으면 그 처리를 하지 않는다).
    → (새 글, {done: [쪽], skipped: {쪽: 사유}}). 바꾸지 못할 쪽은 그대로 두고 사유를 남긴다."""
    figs = figs or {}
    marks = [(int(m.group(1)), m.start(), m.end()) for m in _MARK_RE.finditer(text)]
    pos = {no: k for k, (no, _, _) in enumerate(marks)}
    segs = [text[e:(marks[k + 1][1] if k + 1 < len(marks) else len(text))] for k, (_, _, e) in enumerate(marks)]
    last_page = max(raw) if raw else 0
    done, skipped, out = [], {}, list(segs)
    for no in sorted(new_pages):
        k = pos.get(no)
        if k is None:
            skipped[no] = "쪽 표지 없음"
            continue
        nxt = marks[k + 1][0] if k + 1 < len(marks) else last_page + 1
        # 표 기록도 본다 — 표만 있는 쪽은 판독 원문이 자리표시뿐이라 표지가 없고 표가 이 구간에 들어 있다
        # (실물: 서술편 235·406쪽, 매킨지 110쪽 — 앞 쪽을 바꾸며 표 29줄이 사라짐)
        between = [n for n in range(no + 1, nxt)
                   if len(_norm(_TOKEN_RE.sub("", "\n".join([raw.get(n, ""), *figs.get(n, [])])))) >= _ANCHOR_MIN]
        if between:
            skipped[no] = f"뒤 쪽({between[0]}쪽) 표지가 없어 구간에 그 쪽 글이 섞여 있음"
            continue
        seg = segs[k]
        body = seg.rstrip()
        new = new_pages[no].strip()
        # 이미 끼운 쪽은 그대로 둔다 — 받은 글의 줄이 구간에 글자 그대로 들어 있다(옛 판독은 띄어쓰기·표 모양이
        # 달라 그대로 겹치지 않는다). 끼운 글에 한 번 더 끼우면 쪽 경계 문장을 다시 갈라 조각이 두 번 나온다
        # (실물: 보강을 두 번에 나눠 돌린 책)
        lines = [l for l in new.split("\n") if l.strip()]
        have = set(seg.split("\n"))
        cut = [h for h in have if len(h) >= 20]      # 쪽 경계에서 앞·뒤가 잘려 들어간 줄(받은 줄의 앞머리나 끝)
        if lines and sum(l in have or any(l.startswith(h) or l.endswith(h) for h in cut)
                         for l in lines) >= _APPLIED_MIN * len(lines):
            done.append(no)
            continue
        # 표·도식 없이 긴 문단 하나뿐인 쪽은 뒤 쪽 조각이 같은 줄에 붙고 제목은 쪽 표지 앞에 서서 위 셈에 안 걸린다
        # — 돌릴 때마다 문단이 또 붙었다(실물: 판매의원리2 36·81쪽, 한 번에 1,443자)
        if not re.search(r'\||<t|```|\[도식\]', new) and len(p := max(lines, key=len, default="")) >= 100 and p in seg:
            done.append(no)
            continue
        carry = ""       # 앞 구간에서 뗀 이 쪽 글 — 그 안의 제목 줄을 받은 글에 제목으로 살린다
        top = (_page_top_before_mark(out[k - 1], _table_lines(figs.get(no)),
                                     _table_lines(figs.get(marks[k - 1][0])), new) if k > 0 else None)
        if top is not None:
            prev = out[k - 1]
            carry = prev[top:].rstrip()
            out[k - 1] = prev[:top].rstrip() + prev[len(prev.rstrip()):]
        # 앞 구간 끝의 걸친 문장 — 그 꼬리(이 쪽 첫머리)가 받은 글 앞에 또 있다
        elif k > 0 and (st := _straddle(segs[k - 1], seg, raw.get(no, ""))):
            tail = _norm(segs[k - 1].rstrip()[st[1]:])
            gn, gi = _nmap(new)
            key = tail[-_ANCHOR:]
            i = gn.find(key, 0, len(tail) + 40) if key else -1
            cut = gi[i + len(key) - 1] + 1 if i >= 0 else 0
            if i >= 0 and not _TABLE_CH_RE.search(new[:cut]):      # 줄글로 이어지는 문장 꼬리
                new = new[cut:].lstrip(" \t\n.!?…。\"”’')」』")
            elif (raw_tail := segs[k - 1].rstrip()[st[1]:]) and out[k - 1].rstrip().endswith(raw_tail) \
                    and _share(tail, gn) >= _MATCH_MIN:
                # 문장이 끝나지 않아 이 쪽 첫머리가 길게 앞 구간에 들어가 있고(표·서식 쪽) 받은 글에서는 자리가
                # 다르다 — 받은 글에 다 들어 있으니 앞 구간의 그 몫을 뗀다(안 떼면 같은 글이 두 번 나온다).
                # 앞 구간도 보강된 쪽이면 그 끝에 이어 붙여 둔 몫이 같은 글이다
                prev = out[k - 1]
                body_prev = prev.rstrip()
                left = body_prev[:len(body_prev) - len(raw_tail)]
                ls = left.rfind("\n") + 1
                if re.fullmatch(r'#{1,6} *', left[ls:]):      # 제목 줄이면 '##' 만 남기지 않고 줄째 옮긴다
                    carry, left = left[ls:] + raw_tail, left[:ls]
                out[k - 1] = left.rstrip() + prev[len(body_prev):]
        # 이 구간 끝의 걸친 문장 — 옛 글 그대로 두고, 받은 글 끝의 잘린 앞부분은 뗀다
        keep = ""
        if k + 1 < len(marks) and (st := _straddle(seg, segs[k + 1], raw.get(marks[k + 1][0], ""))):
            keep = body[st[0]:]
            frag = _norm(body[st[0]:st[1]])
            gn, gi = _nmap(new)
            key = frag[:_ANCHOR]
            i = gn.rfind(key) if key else -1
            # 받은 글 끝의 표 칸('| 청구금액 | 110,000 |')은 잘린 문장이 아니다 — 떼지 않고 뒤 쪽 몫만 잇는다
            line = new[new.rfind("\n", 0, gi[i]) + 1:] if i >= 0 else ""
            # 받은 글에서 그 몫이 여러 문단이면 잘린 문장이 아니다 — 문장 끝 없이 한 줄로 이어 붙은 도표 글자(OCR)를
            # 걸친 문장으로 잡은 것이다. 옛 줄을 남기면 두 번째 끼울 때 받은 글로 바뀐다(실물: 매킨지 83·84쪽)
            if i >= 0 and i >= len(gn) - len(frag) - 40 and not _TABLE_CH_RE.search(line) \
                    and "\n\n" not in new[gi[i]:].strip():
                new = new[:gi[i]].rstrip()
            elif key:
                keep = body[st[1]:]          # 잘린 앞부분을 못 찾음 — 받은 글 끝에 뒤 쪽 몫만 잇는다
        # 제목은 이 쪽 몫에서만 찾는다 — 끝에 그대로 두는 글(keep) 속 제목(다음 쪽 제목이 표지 앞에 선 것)까지
        # 넣으면 받은 글에 없다고 쪽 맨 앞에 한 번 더 세운다(실물: part2 451쪽 '## 2.양수도 계약서' 두 번)
        new = _finish(new, carry + "\n" + body[:len(body) - len(keep)], no)
        sep = "\n\n"
        last = new.rstrip().rsplit("\n\n", 1)[-1].strip()
        # 뒤 쪽 몫만 이을 때 받은 글이 줄글 한 줄로, 문장 끝 없이 끝나면 쪽 중간에서 잘린 문장이다 — 문단으로 떼지 않고
        # 옛 글처럼 잇는다(실물: part2 372쪽 '조사하⏎⏎는 회사가')
        # 짧은 줄('목록'·'EDUTRADEHUB'·'FOB 금액 = ①+②')은 표제·로고라 잇지 않는다
        if keep and st and keep == body[st[1]:] and len(_norm(last)) >= 20 and "\n" not in last \
                and not _TABLE_CH_RE.search(last) and "->" not in last \
                and not any(m.end() == len(last) for m in _SENT_END_RE.finditer(last)):
            if body[st[1] - 1].isspace():
                sep = " "
            elif "가" <= keep[0] <= "힣":     # 낱말 중간 — 영문 조각('ncoterms2010)')은 붙이면 더 읽기 어렵다
                sep = ""
        out[k] = sep.join(x for x in (new, keep) if x) + seg[len(body):]
        done.append(no)
    head = text[:marks[0][1]] if marks else text
    return head + "".join(text[s:e] + out[k] for k, (_, s, e) in enumerate(marks)), {"done": done, "skipped": skipped}


# ── 실행 ─────────────────────────────────────────────────────────────────────

def pages_to_send(md_path: Path, pages) -> tuple[list[int], list[int]]:
    """→ (대상 쪽, 보낼 쪽). 보낼 쪽 = 대상 중 쪽 표지가 있고 보관분이 없으며 구간에 뒤 쪽 글이 섞이지 않은 쪽.
    세는 화면(plan)과 보내는 도구(tools/agy_enrich)가 같은 목록을 쓴다."""
    want = targets(pages)
    text = Path(md_path).read_text(encoding="utf-8")
    marked = {int(n) for n in re.findall(r'^\[p\.(\d+)\]$', text, re.M)}
    cache = _read_cache(Path(md_path))
    send = [n for n in want if n in marked and str(n) not in cache]
    # 뒤 쪽 글이 섞여 못 바꾸는 쪽은 실행 때도 보내지 않는다 — 세는 수와 실제 전송 수를 맞춘다
    send = [n for n in send
            if n not in splice(text, {m: "" for m in send}, {p.page_num: p.raw_text for p in pages},
                               {p.page_num: p.figures for p in pages})[1]["skipped"]]
    return want, send


def plan(md_path: Path | str) -> dict:
    """실행 전 확인용 — {targets: 대상 쪽 수, to_send: 보낼 쪽 수(보관분 제외), pdf: 원본 찾음, skip: 사유}."""
    md_path = Path(md_path)
    pages, meta, skip = _load(md_path)
    want, send = pages_to_send(md_path, pages)
    pdf = find_pdf(md_path, meta) if not skip else None
    if not skip and not want:
        skip = "대상 없음(표·그림 감지 기록이 있는 쪽이 없음)"
    elif not skip and send and pdf is None:
        skip = f"원본 PDF 를 찾지 못함({meta.get('source') or '이름 모름'})"
    return {"targets": len(want), "to_send": len(send), "pdf": pdf is not None, "skip": skip}


def _after_write(md_path: Path, text: str) -> None:
    """큰 책 나눔 파일도 새 글로 — 전체 처리·다시 만들기와 같은 뒷정리."""
    import ocr_gradio                       # 순환 import 방지 — 실행 시점에(remake_md 와 같은 방식)
    ocr_gradio._save_notebooklm_parts(md_path, text, [])


def apply_cached(text: str, source_md: Path | str) -> tuple[str, dict]:
    """보관분을 글에 다시 끼운다(다시 보내지 않는다) — 재처리·다시 만들기가 새로 만든 글에 쓴다.
    source_md: 02_결과 의 결과 파일(보관분·쪽 원문 파일을 찾는 기준)."""
    source_md = Path(source_md)
    cache = {int(n): v["md"] for n, v in _read_cache(source_md).items() if v.get("md")}
    if not cache:
        return text, {"done": [], "skipped": {}}
    pages, _, skip = _load(source_md)
    if skip:
        return text, {"done": [], "skipped": {n: skip for n in cache}}
    # 끼우기 전에 양쪽을 같은 모양으로 — 옛 모양으로 끼워 둔 쪽도 '이미 끼운 쪽'으로 알아보고 두 번 끼우지 않는다
    new, rep = splice(fence_diagrams(text), {n: fence_diagrams(t) for n, t in cache.items()},
                      {p.page_num: p.raw_text for p in pages}, {p.page_num: p.figures for p in pages})
    return new, rep


def resplice(md_path: Path | str, backup_dir: Path | None = None, out_dir: Path | None = None) -> dict:
    """보관분만으로 결과 파일을 다시 보강한다. 바뀐 것이 있을 때만 사본을 남기고 덮어쓴다.
    out_dir 을 정하면 원래 파일은 그대로 두고 그 폴더에 같은 이름으로 쓴다."""
    md_path = Path(md_path)
    dst = Path(out_dir) / md_path.name if out_dir else md_path
    text = md_path.read_text(encoding="utf-8")
    new, rep = apply_cached(text, md_path)
    rep["backup"] = None
    if rep["done"] and dst != md_path:
        if not dst.exists() or dst.read_text(encoding="utf-8") != new:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                rep["backup"] = _backup(dst, backup_dir)
            _replace(dst, new)
            _after_write(dst, new)
    elif new != text:
        rep["backup"] = _backup(md_path, backup_dir)
        _replace(md_path, new)
        _after_write(md_path, new)
    return rep


def _backup(md_path: Path, backup_dir: Path | None) -> Path:
    backup_dir = backup_dir or BACKUP_ROOT / f"표도식보강_{time.strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(md_path, backup_dir / md_path.name)
    return backup_dir / md_path.name
