"""MD 일괄 개선 도구 — 재기: 책 MD 하나의 품질 수치, 짝 PDF 찾기, 다섯 갈래로 나누기(읽기만 한다).

고르는 기준은 처리한 날짜가 아니라 품질이다(docs/intents/2026-12-27-MD일괄개선도구.md).
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import remake_md, toc_ebook  # noqa: E402

KEEP, REMAKE, LAYER, REREAD, NO_PDF, ASK = "그대로", "원문으로 재생성", "글자층으로 재생성", "재판독", "PDF 없음", "확인 필요"

RATE_GOOD = 0.9        # 차례 항목 중 본문 제목으로 선 몫이 이만큼이면 좋다
MARK_MISS_OK = 0.15    # 빈 쪽·표지·광고 쪽은 표지가 없는 것이 정상이다
LAYER_NOISE_OK = .1    # 글자층에 잡음·붙은 띄어쓰기가 있는 쪽이 이 몫을 넘으면 사람이 정한다
PAREN_OK = 5           # 빈 괄호는 한자를 못 읽은 자리라 어느 책에나 몇 개는 있다
TRIM_MAX = 6           # PDF 에서 빠진 쪽이 이만큼까지면 판독 원문을 쪽에 맞춰 다시 쓴다(md_remake.align_raw)
SCORE_KEEP = 5         # 나쁜 점수가 이보다 낮으면 그대로 둔다

MARK_RE = re.compile(r'^\[p\.(\d+)\]$', re.M)
_HEAD_RE = re.compile(r'^#{1,6} +(\S.*)$')
_EMPTY_HEAD_RE = re.compile(r'^#{1,6}[ \t]*$', re.M)
_EMPTY_TABLE_RE = re.compile(r'<!-- ((?:표|도식) p\d+-\d+) -->\s*(?:\[p\.\d+\]\s*)?<!-- /\1 -->')
_BROKEN_RE = re.compile('[\ufffd\ue000-\uf8ff\x00-\x08\x0b\x0c\x0e-\x1f]')
_SOURCE_RE = re.compile(r'원본 파일: (.+?)(?: · PDF (\d+)쪽)?(?: · |$)', re.M)
_STAMP_RE = re.compile(r'^\d{8}_\d{6}_')
_TAIL_RE = re.compile(r'^(?:\d{8}|원문|미완|정제완료|기울기 보정|v\d+)$')
_TABLE_ROW_RE = re.compile(r'^(?:\||[ \t]*<tr)', re.M)


def norm(s: str) -> str:
    return "".join(re.findall(r'[0-9a-z가-힣一-鿿]', s.lower()))


def han(s: str) -> str:
    return "".join(re.findall(r'[가-힣]', s))


def read_md(path: Path) -> tuple[str, dict]:
    """→ (줄바꿈을 LF 로 맞춘 글, 파일 모양 {bom, crlf}). UTF-8 이 아니면 ValueError."""
    raw = Path(path).read_bytes()
    text = raw.decode("utf-8-sig")
    return text.replace("\r\n", "\n"), {"bom": raw.startswith(b"\xef\xbb\xbf"), "crlf": b"\r\n" in raw}


def to_bytes(text: str, style: dict) -> bytes:
    """옛 파일과 같은 모양(BOM·줄바꿈)으로."""
    text = text.replace("\r\n", "\n")
    return (("\ufeff" if style.get("bom") else "") + (text.replace("\n", "\r\n") if style.get("crlf") else text)).encode("utf-8")


def header(text: str) -> dict:
    """머리말의 원본 파일 이름과 PDF 쪽수. 없으면 None."""
    m = _SOURCE_RE.search(text[:4000])
    return {"source": m[1].strip() if m else None, "pages": int(m[2]) if m and m[2] else None}


# ── 품질 수치 ────────────────────────────────────────────────────────────────

def book_title(text: str) -> str:
    """머리말에 적힌 책 제목(비교용 글자만). 없으면 빈 글."""
    m = re.search(r'(?m)^> - 책: ([^\n]+?)(?: · |$)', text[:4000])
    return norm(m[1]) if m else ""


def is_chapter(e: dict, multi: bool) -> bool:
    """장·부처럼 빠지면 안 되는 큰 제목인가. multi: 차례가 두 단계 이상인 책(맨 윗단계가 장)."""
    t = e["title"].strip()
    if toc_ebook._CHAPTER_RE.match(t) or toc_ebook._PART_RE.match(t) or re.match(r'(?:프롤로그|에필로그)', t):
        return True
    return multi and e["level"] == 1 and not toc_ebook._BACK_WORD_RE.match(t)


def toc_state(text: str) -> dict:
    """차례 항목이 본문 제목 줄로 섰는지 — 기존 quality 는 장 제목이 통째로 빠져도 '합격'을 줬다(초격차 2·3장)."""
    entries, body = remake_md.parse_result(text)
    heads = [norm(m[1]) for l in body.split("\n") if (m := _HEAD_RE.match(l))]
    used, at, pos = set(), [], 0
    for e in entries:
        n = norm(e["title"])
        hits = [i for i, h in enumerate(heads) if h == n and i not in used]
        k = next((i for i in hits if i >= pos), hits[0] if hits else None)
        at.append(k)
        if k is not None:
            used.add(k)
            pos = k + 1
    if entries and at[0] is None and norm(entries[0]["title"]) == book_title(text) and (
            len(entries) == 1 or entries[1]["level"] <= entries[0]["level"]):
        entries, at = entries[1:], at[1:]              # 차례 쪽 맨 위에 인쇄된 책 이름 — 빠진 장이 아니다
    got = [k for k in at if k is not None]
    multi = len({e["level"] for e in entries}) > 1
    return {"entries": entries, "at": at, "toc": len(entries), "found": len(got), "heads": len(heads),
            "breaks": sum(b < a for a, b in zip(got, got[1:])),
            "missing": [e["title"] for e, k in zip(entries, at) if k is None],
            "lost_chapters": [e["title"] for e, k in zip(entries, at) if k is None and is_chapter(e, multi)]}


BLANK_RE = re.compile(r'[(（]\s*[)）]')
_LONE_BLANK_RE = re.compile(r'(?<![가-힣A-Za-z0-9\u4e00-\u9fff])[(（]\s*[)）]')


def is_quiz(text: str) -> bool:
    """빈칸 채우기 문제가 있는 책인가 — 홀로 선 빈 괄호가 많다. 못 읽은 한자 자리('효제()')는 낱말에 붙는다."""
    lone = len(_LONE_BLANK_RE.findall(text))
    return lone >= 10 and lone * 5 >= len(BLANK_RE.findall(text))


def measure(text: str, pdf_pages: int | None = None, blank: set[int] | None = None) -> dict:
    """책 하나의 품질 수치. pdf_pages 가 있으면 쪽 표지가 빠진 몫도 잰다(blank: 빈 쪽으로 읽힌 쪽 번호)."""
    st = toc_state(text)
    marks = [int(n) for n in MARK_RE.findall(text)]
    body = re.sub(r'(?m)^(?:> .*|\[p\.\d+\]|\|.*)$', '', text)
    want = set(range(1, pdf_pages + 1)) - (blank or set()) if pdf_pages else set()
    return {**{k: st[k] for k in ("toc", "found", "heads", "breaks", "missing", "lost_chapters")},
            "rate": st["found"] / st["toc"] if st["toc"] else 0.0,
            "guessed": bool(re.search(r'장·절: (?:차례를 찾지 못해|차례 쪽이 없어)', text[:20000])),
            "empty_heads": len(_EMPTY_HEAD_RE.findall(text)), "empty_paren": 0 if is_quiz(body) else len(re.findall(r'\(\s*\)', body)),
            "empty_tables": len(_EMPTY_TABLE_RE.findall(text)), "broken": len(_BROKEN_RE.findall(text)),
            "marks": len(marks), "marks_sorted": marks == sorted(set(marks)),
            "marks_missing": sorted(want - set(marks)),
            "table_rows": len(_TABLE_ROW_RE.findall(text)), "diagrams": text.count("```mermaid"),
            "chars": len(re.findall(r'[가-힣A-Za-z]', body))}


def score(m: dict, pdf_pages: int | None = None) -> tuple[float, list[str]]:
    """나쁜 점수(0 = 흠 없음)와 까닭. 점수가 큰 책부터 고친다."""
    out: list[tuple[float, str]] = []
    if not m["toc"]:
        out.append((45, "차례 없음"))
    elif m["guessed"]:
        out.append((35, "차례를 추정으로 만듦"))
    if m["toc"] and m["rate"] < RATE_GOOD:
        out.append(((1 - m["rate"]) * 60, f"차례 정비율 {m['rate']:.0%}"))
    if m["lost_chapters"]:
        out.append((min(30, 10 * len(m["lost_chapters"])), f"빠진 장 제목 {len(m['lost_chapters'])}"))
    if m["breaks"]:
        out.append((min(15, 3 * m["breaks"]), f"제목 순서 어긋남 {m['breaks']}"))
    if pdf_pages and len(m["marks_missing"]) > pdf_pages * MARK_MISS_OK:
        out.append((40 * len(m["marks_missing"]) / pdf_pages, f"쪽 표지 없는 쪽 {len(m['marks_missing'])}/{pdf_pages}"))
    if not m["marks_sorted"]:
        out.append((10, "쪽 표지 순서 어긋남"))
    if m["empty_heads"]:
        out.append((min(10, 2 * m["empty_heads"]), f"빈 제목 {m['empty_heads']}"))
    if m["empty_paren"] > PAREN_OK:
        out.append((min(10, m["empty_paren"] / 5), f"빈 괄호 {m['empty_paren']}"))
    if m["broken"]:
        out.append((min(20, m["broken"]), f"깨진 글자 {m['broken']}"))
    return round(sum(s for s, _ in out), 1), [w for _, w in out]


# ── 짝 PDF ───────────────────────────────────────────────────────────────────

def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()


def book_key(name: str) -> str:
    """이름에서 처리 시각·끝의 날짜·판 번호를 뗀 책 열쇠 — '20261210_011705_초격차_권오현_20261209' → '초격차권오현'."""
    name = _STAMP_RE.sub("", re.sub(r'\.(?:pdf|md)$', '', _nfc(name)))
    parts = name.split("_")
    while len(parts) > 1 and _TAIL_RE.match(parts[-1].strip()):
        parts.pop()
    if len(parts) > 1 and re.fullmatch(r'\d{8}', parts[0]):
        parts.pop(0)
    return re.sub(r'\s+', '', "".join(parts))


def _walk(root: Path, suffix: str, skip: Path | None = None) -> list[Path]:
    """하위 폴더까지. '_'·'.' 로 시작하는 폴더와 결과 폴더(skip)는 보지 않는다."""
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith(("_", ".")) and Path(d, x) != skip)
        out += [Path(d, f) for f in sorted(files) if f.lower().endswith(suffix)]
    return out


def list_books(md_dir: Path, skip: Path | None = None) -> list[Path]:
    return _walk(md_dir, ".md", skip)


class PdfIndex:
    def __init__(self, pdf_dir: Path):
        self.by_name: dict[str, list[Path]] = {}
        self.by_key: dict[str, list[Path]] = {}
        for p in _walk(pdf_dir, ".pdf"):
            self.by_name.setdefault(_nfc(p.name), []).append(p)
            self.by_key.setdefault(book_key(p.name), []).append(p)

    def find(self, md: Path, source: str | None) -> tuple[Path | None, str]:
        """→ (PDF, 어떻게 찾았나). 머리말의 원본 이름이 먼저다. 후보가 여럿이면 (None, 까닭)."""
        if source:
            name = _nfc(source if source.lower().endswith(".pdf") else source + ".pdf")
            if hits := self.by_name.get(name):
                near = [p for p in hits if p.parent == md.parent]
                if len(hits) == 1 or len(near) == 1:
                    return (near or hits)[0], "머리말"
                return None, f"같은 이름 PDF {len(hits)}개"
        for key in dict.fromkeys(book_key(s) for s in (source, md.name) if s):
            if hits := self.by_key.get(key):
                return (hits[0], "책 이름") if len(hits) == 1 else (None, f"비슷한 이름 PDF {len(hits)}개")
        return None, ""


def layer(pdf: Path) -> tuple[bool, int] | None:
    """글자가 든 PDF 면 (글자층을 믿을 만한가, 그림으로 읽어야 할 쪽 수), 아니면 None. 온 책을 살피는 analyze 는
    권당 10초까지 걸려, 몇 쪽 떠 봐서 글자가 있을 때만 부른다. 글자가 깨진 책은 analyze 가 스캔본으로 본다."""
    import pymupdf
    from core import pdf_text_layer as tl
    with pymupdf.open(pdf) as d:
        some = range(0, len(d), max(1, len(d) // 12))
        if sum(tl.real_chars(d[i].get_text()) >= tl.MIN_PAGE_CHARS for i in some) * 4 < len(some):
            return None                                 # 절반이 넘어야 '글자가 든 PDF' 다
    info = tl.analyze(pdf)
    if not info or not info.is_digital:
        return None
    return len(info.noisy_pages) <= info.text_pages * LAYER_NOISE_OK, \
        len({n for n, p in enumerate(info.pages, 1) if tl.real_chars(p) < tl.MIN_PAGE_CHARS} | set(info.garbled_pages))


def pdf_pages(pdf: Path) -> int | None:
    """쪽수. 열 수 없으면 None."""
    import pymupdf
    try:
        with pymupdf.open(pdf) as d:
            return len(d) or None
    except Exception:  # noqa: BLE001 — 깨진 PDF 도 목록에는 남긴다
        return None


# ── 판독 원문 ────────────────────────────────────────────────────────────────

_TOC_WORD_RE = re.compile(r'(?im)^\W*(?:차\s*례|목\s*차|contents)\b')
_TOC_LINE_RE = re.compile(r'(?m)[^\d\n]\W*\d{1,3}[ \t]*$')


def raw_state(raw: Path | None, pdf: Path | None, pages: int | None) -> dict:
    """판독 원문(쪽원문.json)이 지금 PDF 에서 나온 것인가 → {state: 맞음|표본 확인|쪽 맞춤|다름|없음, why, blank, total,
    toc: 차례 쪽으로 보이는 쪽이 있나}.
    쪽수가 같아도 이름이 다르거나 PDF 가 더 새것이면 '표본 확인' — 개선할 때 두 쪽을 읽어 견준다."""
    out = {"state": "없음", "why": "", "blank": set(), "total": None, "toc": True}
    if raw is None or not raw.exists():
        return out
    try:
        d = json.loads(raw.read_text(encoding="utf-8"))
        rows = d["pages"]
    except (ValueError, KeyError, OSError):
        return {**out, "why": "판독 원문을 읽을 수 없음"}
    total = d.get("total_pages") or len(rows)
    out.update(total=total, blank={p["page_num"] for p in rows
                                   if p.get("is_blank") or len((p.get("raw_text") or "").strip()) < 15})
    out["toc"] = any(_TOC_WORD_RE.search(t) or len(_TOC_LINE_RE.findall(t)) >= 8
                     for p in rows[:40] + rows[40:][-10:] if (t := p.get("raw_text") or ""))
    if pdf is None or pages is None:
        return out
    src = d.get("source") or ""
    gap = len(rows) - pages
    if total != len(rows) or not 0 <= gap <= min(TRIM_MAX, pages * .03):
        return {**out, "state": "다름", "why": f"판독 원문 {len(rows)}쪽 / PDF {pages}쪽"}
    same_name = _nfc(Path(src).stem) == _nfc(pdf.stem)
    if not same_name and book_key(src) != book_key(pdf.name):
        return {**out, "state": "다름", "why": f"판독 원문은 다른 파일({src})"}
    if gap:             # 판독한 뒤 PDF 에서 겹친 쪽·빈 쪽을 뺀 책 — 어느 쪽이 빠졌는지 개선할 때 찾는다
        return {**out, "state": "쪽 맞춤", "why": f"판독 원문 {len(rows)}쪽 중 {gap}쪽이 PDF 에서 빠짐"}
    if not same_name or pdf.stat().st_mtime > raw.stat().st_mtime + 2 * 86400:   # 이동식 디스크의 시각 어긋남은 넘긴다
        return {**out, "state": "표본 확인"}
    return {**out, "state": "맞음"}


# ── 나누기 ───────────────────────────────────────────────────────────────────

def classify(points: float, pdf: Path | None, how: str, pages: int | None, head_pages: int | None,
             raw: str, layer: tuple[bool, int] | None = None, no_toc: bool = False) -> tuple[str, str]:
    """→ (갈래, 덧붙일 까닭). no_toc: MD 에도 판독 글에도 차례가 없고 사람이 적어 준 것도 없다."""
    if pdf is None:
        return (ASK, how) if how else (NO_PDF, "")
    if pages is None:
        return ASK, "PDF 를 열 수 없음"
    moved = head_pages is not None and head_pages != pages
    if moved and how != "머리말":
        return ASK, f"이름만 비슷한 PDF 이고 쪽수가 다름(MD {head_pages}쪽 / PDF {pages}쪽)"
    note = f"MD 를 만들 때와 PDF 쪽수가 다름({head_pages} → {pages}쪽) — [p.N] 이 밀렸을 수 있음" if moved else ""
    if points < SCORE_KEEP:
        return KEEP, note
    if raw in ("맞음", "표본 확인", "쪽 맞춤"):
        if no_toc:
            return ASK, "판독 글에 차례 쪽이 없어 다시 만들어도 같음 — 차례를 적어 _책정보 폴더에 넣으면 고칠 수 있음"
        return REMAKE, note
    if layer:
        return (LAYER, note) if layer[0] else (ASK, "글자가 든 PDF 인데 글자층에 잡음이 많음 — 쪽을 열어 보고 갈래를 정하세요")
    return REREAD, note
