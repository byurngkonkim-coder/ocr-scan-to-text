"""표·도식 보강 — 표·도식이 있는 쪽만 다시 받아 그 표·도식을 결과 MD 의 제자리에 넣는다
(intent 2026-12-12-표도식보강). 쪽을 보내고 받는 일은 tools/agy_enrich.py(Antigravity)가 한다(2026-12-19 일원화).

현재 엔진은 표 행의 59% 만 칸을 나누고 도식은 글자 순서가 섞이며 화살표 연결이 없다(무역실무 16쪽 실측).
쪽 그림과 1차가 읽은 글자를 함께 보내면 표는 병합 칸까지, 도식은 글자 도식(→ ↓ ├─)으로 돌아온다.

  대상 쪽  = 쪽 원문 파일에서 표·그림 감지 기록(figures)이나 그림·표 제목 줄이 있는 쪽 — PDF 를 다시 훑지 않는다
  바꾸는 곳 = 표·도식 자리만(core/object_place.py). 본문은 글자 그대로 두고, 자리를 확신할 수 없으면 넣지 않는다
  보관     = 02_결과/_재처리/_표도식/{결과이름}.json — 재처리·다시 만들기 뒤에는 이 보관분만으로 다시 끼운다(요금 0)

쪽 그림 전체(본문 포함)가 구글로 나간다 — 일괄 처리(로컬 전용)에 넣지 않고 사용자가 따로 실행하는 단계다.
조용한 실패 방지: 글자 분량·읽은 글자와의 일치를 검사해 불합격이면 그 쪽은 고치지 않는다.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import time
from collections import Counter
from pathlib import Path

from core import config, diagram_box, layout_detect, object_place, page_store, side_blocks, storage_manager

BACKUP_ROOT = Path(__file__).resolve().parent.parent.parent / "_백업"
INPUT_DIR = Path(__file__).resolve().parent.parent.parent / "01_입력"
CACHE_DIR: Path | None = None    # 보관 폴더를 따로 정할 때(02_결과 밖의 책) — cache_path 참고
_STAMP_RE = re.compile(r'^\d{8}_\d{6}_')
_KEEP_RE = re.compile(r'[0-9A-Za-z가-힣]')
_TOKEN_RE = re.compile(r'⟨TABLE:[^⟩]*⟩')
_DPI_MIN = 200
_LEN_MIN = 0.6        # 응답 글자 수 ÷ 읽은 글자 수 하한
_LEN_MAX = 2.5        # 상한 — 넘으면 지어낸 글 의심
_LINE_ART_RE = re.compile(r'[│├└┌┐┘┬┴┤┼─━┃▲▼◀▶]+')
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
            and (any(not side_blocks.is_block(f) for f in p.figures) or _looks_like_figure(p.corrected_text or p.raw_text))]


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
    """제 보관분 + 같은 책(이름 앞 시각만 다른 결과)이 이미 받은 쪽 — 다시 보내지 않는다. 빌려 오는 쪽은 이 책의
    같은 쪽 글과 맞을 때만(간지를 지운 PDF 로 다시 OCR 한 책은 쪽 번호가 밀려 있다).
    실패 기록은 빌려 오지 않는다(다시 시도할 수 있게)."""
    p = cache_path(md_path)
    book = _STAMP_RE.sub("", p.stem)
    got = {}
    for q in p.parent.glob(f"*{glob.escape(book)}.json") if p.parent.is_dir() else ():
        if q != p and _STAMP_RE.sub("", q.stem) == book:
            got.update({n: v for n, v in _read_json(q).items() if v.get("md")})
    if got and (pages := _load(md_path)[0]):
        hints = {str(q.page_num): hints_of(q) for q in pages}
        got = {n: v for n, v in got.items() if n in hints and not check(v["md"], hints[n])}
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


def _share(want: str, got: str) -> float:
    """want 의 두 글자 묶음 중 got 에도 있는 몫(순서 무관). 둘 다 _norm 한 글."""
    a, b = (Counter(s[i:i + 2] for i in range(len(s) - 1)) for s in (want, got))
    return sum((a & b).values()) / max(1, sum(a.values()))


def hints_of(page) -> str:
    """Antigravity 에 함께 보내는 '읽은 글자' — 판독 원문과 감지한 표."""
    figs = [f for f in page.figures if not object_place.EMPTY_RE.search(f)]      # 빈 식별자는 읽은 글자가 아니다
    return _TOKEN_RE.sub("", "\n".join([page.raw_text, *figs])).strip()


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


# ── 도식 모양 다듬기 ────────────────────────────────────────────────────────

def fence_diagrams(text: str) -> str:
    """[도식]·[연결] 을 Mermaid 흐름도로 바꾼다(2026-12-20 사용자 요청). 연결 목록에 없는 그림 속 글자는 그 아래에 적는다.
    연결을 읽지 못한 도식은 받은 글자 도식을 코드 상자(```text)에 그대로 넣는다 — 그냥 두면 MD 보기 화면이 줄바꿈과
    들여쓰기를 없애 한 문단으로 뭉개진다(2026-12-19 신고). 이미 코드 상자에 든 도식은 두므로 여러 번 돌려도 같다."""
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
        body, kind, rest = lines[start:end], "text", []
        if (edges is not None and (links := diagram_box.parse(lines[edges + 1:end]))
                and diagram_box.is_flow(lines[start:edges], lines[edges + 1:end])):
            rest = [t for l in diagram_box.leftover(lines[start:edges], links)
                    if (t := " ".join(_LINE_ART_RE.sub(" ", l).split()))]
            body, kind = diagram_box.mermaid(links), "mermaid"
        while body and not body[-1].strip():
            body.pop()
        out += ["```" + kind, *body, "```"]
        if len(_norm("".join(rest))) > len(_norm("".join(lines[start:edges]))) / 2:
            # 연결보다 상자 속 목록이 많은 그림 — 한 줄로 풀면 어느 상자의 글인지 잃으므로 받은 글자 도식을 함께 둔다
            out += ["", "```text", *"\n".join(lines[start:edges]).rstrip().split("\n"), "```"]
        elif rest:
            out.append("그림 속 다른 글자: " + " / ".join(rest))
        i = end
    return "\n".join(out)


# ── 실행 ─────────────────────────────────────────────────────────────────────

def pages_to_send(md_path: Path, pages) -> tuple[list[int], list[int]]:
    """→ (대상 쪽, 보낼 쪽). 보낼 쪽 = 대상 중 보관분이 없는 쪽.
    세는 화면(plan)과 보내는 도구(tools/agy_enrich)가 같은 목록을 쓴다."""
    seen = layout_detect.known(Path(md_path))
    if seen is None:
        want = targets(pages)
    else:                       # 배치 감지를 마친 책 — 표·도식이 실제로 있는 쪽만(앞뒤 표지 제외)
        edge = {min(seen, default=0), max(seen, default=0)}
        want = [p.page_num for p in pages if not p.is_blank and seen.get(p.page_num) and p.page_num not in edge]
    cache = _read_cache(Path(md_path))
    send = [n for n in want if str(n) not in cache]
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
    source_md: 02_결과 의 결과 파일(보관분을 찾는 기준). → (새 글, {done: [넣은 쪽], skipped: {식별자: 못 넣은 사유}})"""
    source_md = Path(source_md)
    cache = {int(n): v["md"] for n, v in _read_cache(source_md).items() if v.get("md")}
    if not cache:
        return text, {"done": [], "skipped": {}}
    new, rep = object_place.put(fence_diagrams(text), cache, _finish)
    page = lambda name: int(re.search(r" p(\d+)-", name).group(1))
    return new, {"done": sorted({page(n) for n in rep["done"]}), "skipped": rep["held"]}


def _finish(md: str, page_num: int) -> str:
    """받은 표·도식 → 넣을 모양. 도식은 Mermaid 로 바꾸고 원본 쪽을 적는다."""
    md = fence_diagrams(md).rstrip()
    return f"{md}\n(도식 원본: PDF {page_num}쪽)" if "[도식]" in md and "(도식 원본:" not in md else md


def _base_path(md_path: Path) -> Path:
    return cache_path(md_path).parent / "_바탕" / f"{Path(md_path).stem}.json"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def save_base(md_path: Path, base: str, out: str) -> None:
    """보강 전 글(바탕)과 그것으로 만든 결과의 지문 — 다음에는 결과가 아니라 바탕에서 다시 만든다."""
    p = _base_path(md_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _replace(p, json.dumps({"out": _sha(out), "base": base}, ensure_ascii=False))


def _base_of(md_path: Path, text: str) -> str:
    """다시 끼울 때 출발할 글. 결과가 마지막으로 쓴 그대로면 바탕, 아니면(사람이 고쳤거나 새로 만든 글) 지금 글."""
    b = _read_json(_base_path(md_path))
    return b["base"] if b and b.get("out") == _sha(text) else text


def resplice(md_path: Path | str, backup_dir: Path | None = None, out_dir: Path | None = None) -> dict:
    """보관분만으로 결과 파일을 다시 보강한다. 바뀐 것이 있을 때만 사본을 남기고 덮어쓴다.
    out_dir 을 정하면 원래 파일은 그대로 두고 그 폴더에 같은 이름으로 쓴다."""
    md_path = Path(md_path)
    dst = Path(out_dir) / md_path.name if out_dir else md_path
    text = md_path.read_text(encoding="utf-8")
    base = _base_of(md_path, text)      # 고친 글에 또 끼우지 않는다(두 번 돌리면 달라지던 책 250권 중 20권)
    new, rep = apply_cached(base, md_path)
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
    if dst == md_path and rep["done"]:
        save_base(md_path, base, new)
    return rep


def _backup(md_path: Path, backup_dir: Path | None) -> Path:
    backup_dir = backup_dir or BACKUP_ROOT / f"표도식보강_{time.strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(md_path, backup_dir / md_path.name)
    return backup_dir / md_path.name
