"""MD 일괄 개선 도구 — 진단·개선·교체 실행부. 사용자는 START_MD개선.bat 창(md_batch_ui.py)에서 쓴다.

명령으로 쓸 때(engine 폴더에서):
    venv/Scripts/python.exe -X utf8 tools/md_batch.py 진단 --md MD폴더 [--pdf PDF폴더] [--out 결과폴더]
    venv/Scripts/python.exe -X utf8 tools/md_batch.py 개선 --out 결과폴더 [--권수 10] [--대상 모두|재생성|재판독] [--동시 1]
    venv/Scripts/python.exe -X utf8 tools/md_batch.py AI교정 --out 결과폴더 [--권수 10]      ← 의심 낱말 앞뒤 글이 구글로 나간다
    venv/Scripts/python.exe -X utf8 tools/md_batch.py 교체 --out 결과폴더 --목록 교체할책.txt
결과폴더: 진단_시각.csv · 점검표.csv · 고친목록.csv · 검토목록.csv · 교체기록.csv · _책정보/(사람이 넣는 차례) · _작업중/(임시 새MD·판독·초안 — 교체 후 자동 정리) · _멈춤
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, as_completed, wait
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("PYMUPDF_MESSAGE", "path:" + os.devnull)      # 엔진의 `import fitz` 마다 나오는 영어 안내 — PDF 오류는 예외로 온다
os.environ.setdefault("TQDM_DISABLE", "1")                          # 표 인식기의 영어 진행 막대

import md_ask as ma  # noqa: E402
import md_check as mc  # noqa: E402
import md_proof as mp  # noqa: E402

ENGINE = Path(__file__).resolve().parent.parent
ROOT = ENGINE.parent
OUT = ROOT / "03_MD개선"
UPLOADS = ENGINE / "storage" / "uploads"
INFO = ROOT / "02_결과" / "_재처리" / "_책정보"      # OCR 프로그램 재처리 때 사람이 적어 둔 것(읽기만)
STOP, LOG, SWAPS, FIXES, REVIEWS = "_멈춤", "점검표.csv", "교체기록.csv", "고친목록.csv", "검토목록.csv"
WORK_DIR = "_작업중"
_LEGACY_DIRS = ("새MD", "_판독", "_책정보_초안")
SEC_PAGE, SEC_BOOK, SEC_ALIGN = 18, 90, 180      # 그림으로 읽는 쪽당 · 다시 만들기 책당 · 쪽 맞춤 책당(2026-12-27 실측)
SEC_AI = 100                                     # AI 교정 책당(질문 1.8개 × 약 150초 ÷ 동시 3개)
SEC_PROOF = 1                                    # 띄어쓰기·오독 교정 쪽당(한 번 더 읽기)
NO_PROOF = "건너뜀 — 이 PC 에 윈도우 한국어 문자 인식이 없음"
SUSPECT = "의심 말"
TABLE_LESS = "표·도식 줄어듦"
BORN = "함 — PDF 에 든 글자를 따름"
NEED_REREAD = "재판독 필요"
WORK = (mc.REMAKE, mc.LAYER, mc.REREAD)

DIAG_COLS = ["고름", "순서", "갈래", "나쁜 점수", "MD", "PDF", "PDF 찾은 방법", "MD 쪽수", "PDF 쪽수", "차례 항목",
             "제목으로 선 항목", "정비율(%)", "제목 수", "빠진 장 제목 수", "빠진 장 제목", "제목 순서 어긋남", "빈 제목",
             "빈 괄호", "깨진 글자", "쪽 표지 수", "표지 없는 쪽", "빈 표 표지", "판독 원문", "까닭", "비고", "예상 분"]
LOG_COLS = ["시각", "MD", "판정", "까닭", "방법", "나쁜 점수 전", "나쁜 점수 후", "정비율 전(%)", "정비율 후(%)", "제목 전",
            "제목 후", "빠진 장 제목 후", "본문에 없는 제목", "자리를 정해 넣은 제목", "옮긴 쪽 표지", "빈 괄호 전", "빈 괄호 후",
            "본문 글자 전", "본문 글자 후", "판독했는데 없는 줄", "옛 MD 에만 있는 글", "잘 안 읽힌 쪽", "빈 쪽으로 넘긴 쪽", "본문에 되돌린 글 상자", "되살린 빈칸", "보강 안 한 표·도식 자리",
            "제 쪽으로 옮긴 제목", "딴 쪽에 선 제목", "되살린 줄",
            "교정", "고친 띄어쓰기", "넣은 부호", "고친 글자", "사람이 볼 말", "교정 못 한 쪽",
            "AI 교정", "AI 가 고친 글자", "차례 출처", "초", "MD 폴더", "옛 지문", "새 지문"]
SWAP_COLS = ["시각", "MD", "결과", "까닭", "나쁜 점수 전", "나쁜 점수 후", "정비율 전(%)", "정비율 후(%)", "제목 전", "제목 후",
             "옛 지문", "새 지문", "휴지통의 옛 MD 이름", "휴지통 파일"]

FIX_COLS = ["책", "쪽", "종류", "지금", "판독", "까닭", "앞뒤 글", "같은 판독", "점수 차", "MD 폴더"]
REVIEW_COLS = ["책", "횟수", "종류", "지금", "판독", "까닭", "쪽", "앞뒤 글", "같은 판독", "점수 차", "MD 폴더"]


# ── 파일 ─────────────────────────────────────────────────────────────────────

def _rel_stem(rel: str) -> str:
    return rel[:-3] if rel.lower().endswith(".md") else rel


def work_md(out: Path, rel: str) -> Path:
    return out / WORK_DIR / rel


def work_raw(out: Path, rel: str) -> Path:
    return out / WORK_DIR / f"{_rel_stem(rel)}.json"


def work_proof(out: Path, rel: str) -> Path:
    return out / WORK_DIR / f"{_rel_stem(rel)}.교정.json"


def work_draft(out: Path, rel: str) -> Path:
    return out / WORK_DIR / f"{_rel_stem(rel)}.txt"


def _prune_empty(path: Path, stop: Path) -> None:
    """path 부터 stop 바로 아래까지 빈 폴더만 위로 지운다."""
    stop_r = stop.resolve()
    cur = path.resolve()
    while cur != stop_r and cur.is_relative_to(stop_r):
        try:
            if not cur.is_dir() or any(cur.iterdir()):
                break
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def migrate_legacy(out: Path) -> int:
    """예전 임시 폴더(새MD·_판독·_책정보_초안)의 파일을 _작업중/ 으로 모으고 빈 폴더를 지운다."""
    moved = 0
    for legacy_name in _LEGACY_DIRS:
        legacy = out / legacy_name
        if not legacy.is_dir():
            continue
        dirs: list[Path] = []
        for root, subdirs, files in os.walk(legacy):
            root_p = Path(root)
            dirs.append(root_p)
            for name in files:
                src = root_p / name
                dst = out / WORK_DIR / src.relative_to(legacy)
                try:
                    if dst.exists():
                        src.unlink()
                    else:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        src.replace(dst)
                    moved += 1
                except OSError:
                    pass
        for d in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
            _prune_empty(d, out)
    return moved


def cleanup_book(out: Path, rel: str) -> tuple[int, list[str]]:
    """교체가 끝난 책의 임시 작업 파일만 지우고 빈 폴더를 정리한다. → (지운 수, 못 지운 파일명)."""
    base = _rel_stem(rel)
    targets = [
        work_md(out, rel),
        work_raw(out, rel),
        out / WORK_DIR / f"{base}.판독중.json",
        work_proof(out, rel),
        out / WORK_DIR / f"{base}.교정.tmp",
        work_draft(out, rel),
        # 예전 폴더에 남은 파일도 함께 정리
        out / "새MD" / rel,
        out / "_판독" / f"{base}.json",
        out / "_판독" / f"{base}.판독중.json",
        out / "_판독" / f"{base}.교정.json",
        out / "_책정보_초안" / f"{Path(rel).name.removesuffix('.md')}.txt",
    ]
    removed, locked, parents = 0, [], set()
    for p in targets:
        if not p.exists():
            continue
        parents.add(p.parent)
        try:
            p.unlink()
            removed += 1
        except OSError:
            locked.append(p.name)
    for d in sorted(parents, key=lambda x: len(x.parts), reverse=True):
        _prune_empty(d, out)
    return removed, locked


def prepare(out: Path) -> Path:
    """결과 폴더. 책 본문(저작물)이 저장소에 올라가지 않게 .gitignore 를 함께 둔다."""
    out.mkdir(parents=True, exist_ok=True)
    if not (out / ".gitignore").exists():
        (out / ".gitignore").write_text("*\n", encoding="utf-8")
    migrate_legacy(out)
    return out


def load_settings(out: Path = OUT) -> dict:
    try:
        return json.loads((out / "_설정.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(values: dict, out: Path = OUT) -> None:
    prepare(out)
    (out / "_설정.json").write_text(json.dumps({**load_settings(out), **values}, ensure_ascii=False, indent=1), encoding="utf-8")


def read_csv(path: Path) -> list[dict]:
    """엑셀에서 고쳐 저장하면 CP949 가 되기도 한다."""
    if not path.exists():
        return []
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def append_csv(path: Path, cols: list[str], row: dict) -> None:
    """한 줄 덧붙이기. 예전에 만든 표에 없는 칸이 있으면 표를 넓힌다."""
    def write():
        old = read_csv(path) if path.exists() else []
        if old and list(old[0]) != cols:
            write_csv(path, cols, old)
        new = not path.exists()
        with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.DictWriter(f, cols, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)
    _patiently(path, write)


def put_rows(path: Path, cols: list[str], book: tuple[str, str], rows: list[dict]) -> None:
    """모든 책을 담은 목록 하나에서 그 책(이름, MD 폴더)의 줄만 새것으로 바꾼다."""
    def write():
        keep = [r for r in read_csv(path) if (r["책"], r["MD 폴더"]) != book]
        tmp = path.with_suffix(".tmp")
        write_csv(tmp, cols, keep + [{**r, "책": book[0], "MD 폴더": book[1]} for r in rows])
        os.replace(tmp, path)
    _patiently(path, write)


def _patiently(path: Path, write) -> None:
    """엑셀로 열어 둔 파일이면 닫을 때까지 기다린다 — 몇 시간 돌린 결과를 버리지 않는다."""
    told = False
    while True:
        try:
            return write()
        except PermissionError:
            if not told:
                print(f"⚠ {path.name} 이 열려 있어 기다립니다 — 엑셀에서 닫아 주세요", flush=True)
                told = True
            time.sleep(3)


def last_rows(out: Path) -> dict[str, dict]:
    """점검표에서 책마다 마지막 줄. 열쇠는 (MD 폴더, 이름) — 다른 폴더의 같은 이름과 섞지 않는다."""
    return {f"{r['MD 폴더']}|{r['MD']}": r for r in read_csv(out / LOG)}


def latest_diagnosis(out: Path) -> Path | None:
    return max(out.glob("진단_*.csv"), default=None, key=lambda p: p.name)


class Lock:
    """같은 결과 폴더로 두 번 돌리지 않는다. 프로그램이 죽으면 저절로 풀린다."""

    def __init__(self, out: Path):
        self.path = prepare(out) / "_실행중"

    def __enter__(self):
        import msvcrt
        self.f = self.path.open("a+")
        try:
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.f.close()
            raise SystemExit("이미 다른 창에서 개선이나 교체를 하고 있습니다") from None
        return self

    def __exit__(self, *_):
        self.f.close()


# ── 1. 진단 ──────────────────────────────────────────────────────────────────

_INDEX: mc.PdfIndex | None = None
_PROOF = False


def _init_diag(pdf_dir: Path, proof: bool = False) -> None:
    global _INDEX, _PROOF
    _INDEX, _PROOF = mc.PdfIndex(pdf_dir), proof


def raw_file(out: Path, rel: str) -> Path:
    """판독 원문 — 이 도구가 새로 읽은 것이 있으면 그것, 없으면 OCR 프로그램 보관소."""
    mine = work_raw(out, rel)
    return mine if mine.exists() else UPLOADS / f"{Path(rel).name.removesuffix('.md')}_쪽원문.json"


def diagnose_one(md_dir: Path, pdf_dir: Path, out: Path, path: Path, last: dict | None) -> dict:
    rel = str(path.relative_to(md_dir))
    row = {c: "" for c in DIAG_COLS} | {"MD": rel}
    try:
        text, _ = mc.read_md(path)
    except (OSError, UnicodeDecodeError) as e:
        return row | {"갈래": mc.ASK, "비고": f"MD 를 읽을 수 없음({type(e).__name__})", "나쁜 점수": 0}
    head = mc.header(text)
    pdf, how = _INDEX.find(path, head["source"])
    pages = mc.pdf_pages(pdf) if pdf else None
    raw = mc.raw_state(raw_file(out, rel), pdf, pages)
    if last and NEED_REREAD in last["까닭"] and raw["state"] != "맞음":
        raw = {**raw, "state": "다름", "why": "지난 개선에서 판독 원문이 PDF 와 맞지 않았음"}
    base = head["pages"] or pages                     # 쪽 표지는 MD 를 만들 때의 쪽수로 잰다
    m = mc.measure(text, base, raw["blank"] if raw["total"] == base else None)
    points, why = mc.score(m, base)
    no_toc = not m["toc"] and not raw["toc"] and not any((d / f"{path.stem}.txt").exists() for d in (out / "_책정보", INFO))
    kind, note = mc.classify(points, pdf, how, pages, head["pages"], raw["state"], no_toc=no_toc)
    layer = mc.layer(pdf) if kind == mc.REREAD else None
    if layer:
        kind, note = mc.classify(points, pdf, how, pages, head["pages"], raw["state"], layer)
    notes = [x for x in (note, raw["why"] if kind != mc.KEEP else "") if x]
    if last and kind in WORK:
        notes.append(f"지난 개선 {last['시각'][:10]}: {last['판정']}")
    sec = {mc.REMAKE: SEC_BOOK + (SEC_ALIGN if raw["state"] != "맞음" else 0),
           mc.LAYER: SEC_BOOK + (layer[1] if layer else 0) * SEC_PAGE,
           mc.REREAD: SEC_BOOK + (pages or 0) * SEC_PAGE}.get(kind, 0)
    if sec and _PROOF:
        sec += (pages or 0) * SEC_PROOF
    return row | {
        "고름": "O" if kind in WORK else "", "갈래": kind, "나쁜 점수": points,
        "PDF": str(pdf.relative_to(pdf_dir)) if pdf else "", "PDF 찾은 방법": how if pdf else "",
        "MD 쪽수": head["pages"] or "", "PDF 쪽수": pages or "", "차례 항목": m["toc"], "제목으로 선 항목": m["found"],
        "정비율(%)": round(m["rate"] * 100), "제목 수": m["heads"], "빠진 장 제목 수": len(m["lost_chapters"]),
        "빠진 장 제목": " / ".join(t[:40] for t in m["lost_chapters"][:10]), "제목 순서 어긋남": m["breaks"],
        "빈 제목": m["empty_heads"], "빈 괄호": m["empty_paren"], "깨진 글자": m["broken"], "쪽 표지 수": m["marks"],
        "표지 없는 쪽": len(m["marks_missing"]), "빈 표 표지": m["empty_tables"], "판독 원문": raw["state"],
        "까닭": " · ".join(why), "비고": " · ".join(notes), "예상 분": round(sec / 60, 1) if sec else ""}


def summary(rows: list[dict], workers: int = 1) -> str:
    lines = []
    for kind in (mc.KEEP, *WORK, mc.NO_PDF, mc.ASK):
        got = [r for r in rows if r["갈래"] == kind]
        mins = sum(float(r["예상 분"] or 0) for r in got)
        lines.append(f"  {kind}: {len(got)}권" + (f" · 한 권씩 {span(mins)}" if mins else ""))
    return "\n".join(lines)


def span(mins: float) -> str:
    return f"약 {mins:.0f}분" if mins < 90 else f"약 {mins / 60:.0f}시간" if mins < 60 * 48 else f"약 {mins / 1440:.1f}일"


def diagnose(md_dir: Path, pdf_dir: Path, out: Path, workers: int = 3) -> Path:
    prepare(out)
    books = mc.list_books(md_dir, out)
    if not books:
        raise SystemExit(f"MD 파일이 없습니다: {md_dir}")
    print(f"MD {len(books)}권을 진단합니다(읽기만 합니다)", flush=True)
    last, rows = last_rows(out), []
    with ProcessPoolExecutor(min(workers, len(books)), initializer=_init_diag, initargs=(pdf_dir, mp.available())) as ex:
        jobs = {ex.submit(diagnose_one, md_dir, pdf_dir, out, p, last.get(f"{md_dir}|{p.relative_to(md_dir)}")): p for p in books}
        for n, job in enumerate(as_completed(jobs), 1):
            try:
                rows.append(job.result())
            except Exception as e:  # noqa: BLE001 — 한 권 때문에 진단 전체를 버리지 않는다
                rows.append({c: "" for c in DIAG_COLS} | {"MD": str(jobs[job].relative_to(md_dir)), "갈래": mc.ASK,
                                                         "나쁜 점수": 0, "비고": f"진단 오류 {type(e).__name__}: {e}"})
            if n % 50 == 0 or n == len(books):
                print(f"  {n}/{len(books)}", flush=True)
    rows.sort(key=lambda r: (-float(r["나쁜 점수"]), r["MD"]))
    for i, r in enumerate(rows, 1):
        r["순서"] = i
    path = out / time.strftime("진단_%Y%m%d_%H%M%S.csv")
    write_csv(path, DIAG_COLS, rows)
    save_settings({"md_dir": str(md_dir), "pdf_dir": str(pdf_dir)}, out)
    print(summary(rows), flush=True)
    print(f"진단표: {path}", flush=True)
    return path


# ── 2. 개선과 판정 ───────────────────────────────────────────────────────────

def _read_page(pdf: Path):
    """PDF 한 쪽을 로컬 OCR 로 읽는 함수 — 판독 원문이 이 PDF 것인지 견줄 때."""
    import ocr_gradio as og

    def read(n: int) -> str:
        return og._process_page(og._render_page(pdf, n), n, "kor+eng", False, True, True, False, 0, correct=False)[0].raw_text or ""
    return read


def info_file(out: Path, stem: str) -> Path:
    """사람이 고친 책정보 — 이 도구의 _책정보, 없으면 OCR 프로그램의 것."""
    mine = out / "_책정보" / f"{stem}.txt"
    return mine if mine.exists() else INFO / f"{stem}.txt"


def write_draft(out: Path, rel: str, md: str, pdf: str, missing: list[str]) -> None:
    """스스로 만든 차례를 책정보 파일 형식으로 — 사람이 PDF 를 보고 고쳐 _책정보 폴더에 넣으면 그것을 쓴다."""
    from core import remake_md
    entries = remake_md.parse_result(md)[0]
    dst = work_draft(out, rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tail = lambda t: " -" if t[-1:].isdigit() else ""        # 끝 숫자를 쪽번호로 읽지 않게
    body = "\n".join("  " * (e["level"] - 1) + e["title"] + tail(e["title"]) for e in entries)
    dst.write_text(
        f"책: \n저자: \n출처: 원본 PDF {pdf}\n\n차례: 자동으로 만든 초안 — PDF 차례 쪽을 보고 고친 뒤 _책정보 폴더로 옮기세요\n{body}\n",
        encoding="utf-8")


def _limit(threads: int) -> None:
    import reread_pdf
    reread_pdf._limit_threads(threads)
    import md_remake
    md_remake.local_only()


def correct(out: Path, rel: str, pdf: Path, md: str) -> tuple[str | None, dict, list[str]]:
    """띄어쓰기·오독 교정 → (고친 MD, 점검표 칸과 두 목록, 불합격 까닭). 멈춤이면 MD 자리에 None."""
    row = {"교정": NO_PROOF, "고친 띄어쓰기": 0, "넣은 부호": 0, "고친 글자": 0, "사람이 볼 말": 0, "교정 못 한 쪽": ""}
    if not mp.available():
        return md, row, []
    layer = mc.layer(pdf)
    if born := bool(layer and layer[0]):                  # 문자 인식보다 PDF 에 든 글자가 정확하다
        import md_remake as mr
        from core import page_store, pdf_text_layer as tl
        read, meta = page_store.load(saved) if (saved := work_raw(out, rel)).exists() else ([], {})
        if mr.LAYER_NOTE in meta.get("notes", []):        # 깨진 글꼴을 되살리는 데 오래 걸린다 — 저장해 둔 것을 쓴다
            texts = {p.page_num: p.raw_text or "" for p in read}
        else:
            info = tl.analyze(pdf, repair=False)
            texts = {n: t for n, t in enumerate(info.pages, 1) if n not in info.garbled_pages}
        pages = mp.layer_pages(texts)
    else:
        pages = mp.read_pages(pdf, work_proof(out, rel), out / STOP)
        if pages is None:
            return None, row, []
        born = mp.born_digital(pdf)
    new, rep = mp.proof(md, pages, letters=not born, layer=bool(layer and layer[0]))
    review = mp.grouped(rep["review"])
    count = lambda kind: sum(d["종류"] == kind for d in rep["done"])
    return new, row | {FIXES: rep["done"], REVIEWS: review, "교정": BORN if born else "함", "고친 띄어쓰기": rep["spaces"], "넣은 부호": count("부호"), "고친 글자": count("글자"),
                       "사람이 볼 말": len(review), "교정 못 한 쪽": " ".join(map(str, rep["unread"]))}, mp.damage(md, new, rep)


def improve_one(md_dir: Path, pdf_dir: Path, out: Path, rel: str, pdf_rel: str, kind: str) -> dict | None:
    """한 권 → 점검표 한 줄. 멈춤이면 None(읽은 쪽은 저장돼 있어 다음에 이어진다)."""
    if (out / STOP).exists():
        return None
    import md_remake as mr
    import reread_pdf as rp
    from core import page_store, typo_suspects
    mr.local_only()
    t, stem = time.time(), Path(rel).name.removesuffix(".md")
    md_path, pdf = md_dir / rel, pdf_dir / pdf_rel
    old_bytes = md_path.read_bytes()
    old, style = mc.read_md(md_path)
    row = {"시각": time.strftime("%Y-%m-%d %H:%M"), "MD": rel, "MD 폴더": str(md_dir), "방법": kind,
           "옛 지문": hashlib.sha256(old_bytes).hexdigest()}
    total, mine = mc.pdf_pages(pdf), work_raw(out, rel)
    raw = raw_file(out, rel)
    state = mc.raw_state(raw, pdf, total)["state"]
    if kind in (mc.LAYER, mc.REREAD) and state != "맞음":
        part = out / WORK_DIR / f"{_rel_stem(rel)}.판독중.json"       # 다 읽은 뒤에만 판독 원문 이름으로 — 읽다 만 것을 쓰지 않게
        part.parent.mkdir(parents=True, exist_ok=True)
        # 글자층이 있는 PDF 는 reread_pdf 가 판독을 거부한다(말하는 습관을 바꿔라) — 글자층을 그대로 쓴다
        if (mr.read_layer if mc.layer(pdf) else rp.read_pages)(pdf, part, out / STOP) is None:
            return None
        os.replace(part, mine)
        raw = mine
    elif state in ("표본 확인", "쪽 맞춤"):
        pages, meta = page_store.load(raw)
        got = mr.align_raw(pages, total, _read_page(pdf))
        if got is None:
            return row | {"판정": mc.ASK, "까닭": f"판독 원문이 지금 PDF 와 맞지 않음 — {NEED_REREAD}", "초": round(time.time() - t)}
        raw = page_store.save(mine, got[0], {**meta, "source": pdf.name, "total_pages": total, "renumbered": got[1]})
    elif state != "맞음":
        return row | {"판정": mc.ASK, "까닭": f"쓸 수 있는 판독 원문이 없음 — {NEED_REREAD}", "초": round(time.time() - t)}
    pages, meta = page_store.load(raw)
    kept = meta.get("running") or {}                      # 이어서 할 때는 이미 빼 둔 것이 있다
    ran = mr.strip_running(pages, kept) if mr.LAYER_NOTE in meta.get("notes", []) else 0
    if kept:
        meta = {**meta, "running": kept}
    if (boxes := mr.unbox(pages)) or ran:
        raw = page_store.save(mine, pages, meta)
    info = info_file(out, stem)
    # 받아 둔 표·도식은 쪽 번호로 찾는다 — 옛 MD 와 쪽이 같거나 옮길 번호를 아는 책만
    same = page_store.load(raw)[1].get("renumbered") or mc.header(old)["pages"] == total
    before = mc.measure(old)
    old_toc = None if before["guessed"] else mc.toc_state(old)["entries"]
    new, rep = mr.rebuild_book(raw, stem, pdf.name, info, md_path if same else None, old_toc)
    new, fixed, broke = correct(out, rel, pdf, new)
    if new is None:
        return None
    rep["proofed"] = fixed["고친 띄어쓰기"] + fixed["넣은 부호"] + fixed["고친 글자"]
    why, a, b = mr.judge(old, new, rep, total)
    why += broke
    if not rep["from_info"] and (out / "_책정보" / f"{stem}.txt").exists():
        why.append("넣어 준 _책정보 파일에서 차례를 읽지 못함 — 첫 줄 '책:' 다음에 '차례:' 줄이 있어야 함")
    dst = work_md(out, rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = mc.to_bytes(new, style)
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dst)
    fixed[REVIEWS] = fixed.get(REVIEWS, []) + [
        {"횟수": s["count"], "종류": SUSPECT, "지금": s["wrong"], "판독": s["suggestion"], "까닭": "사전으로 본 의심 — PDF 를 읽은 것이 아님",
         "앞뒤 글": s["context"]} for s in typo_suspects.find(new)]
    fixed["사람이 볼 말"] = len(fixed[REVIEWS])
    if not rep["from_info"]:
        write_draft(out, rel, new, pdf.name, b["missing"])
    dim = [p.page_num for p in rep["pages"] if p.needs_review or (p.raw_text and p.confidence < 80)]
    return row | {
        "판정": mc.ASK if why else "합격", "까닭": " · ".join(why), "나쁜 점수 전": a["score"], "나쁜 점수 후": b["score"],
        "정비율 전(%)": round(a["rate"] * 100), "정비율 후(%)": round(b["rate"] * 100), "제목 전": a["heads"], "제목 후": b["heads"],
        "빠진 장 제목 후": " / ".join(b["lost_chapters"]), "본문에 없는 제목": " / ".join(b["missing"][:20]),
        "자리를 정해 넣은 제목": " / ".join(rep["placed"]), "옮긴 쪽 표지": " ".join(map(str, rep["marks_moved"])),
        "빈 괄호 전": a["empty_paren"], "빈 괄호 후": b["empty_paren"], "본문 글자 전": a["chars"], "본문 글자 후": b["chars"],
        "판독했는데 없는 줄": " / ".join(x[:60] for x in b["lost_raw"][:10]),
        "옛 MD 에만 있는 글": " / ".join(x[:60] for x in b["lost_old"][:10]),
        "잘 안 읽힌 쪽": " ".join(map(str, dim)),
        "빈 쪽으로 넘긴 쪽": " ".join(str(p.page_num) for p in rep["pages"] if p.is_blank), "본문에 되돌린 글 상자": boxes,
        "제 쪽으로 옮긴 제목": len(rep.get("heads_moved", [])), "딴 쪽에 선 제목": " / ".join(b.get("wrong_heads", [])[:20]),
        "되살린 줄": len(rep.get("rows_back", [])),
        "되살린 빈칸": rep["blanks"], "보강 안 한 표·도식 자리": rep["empty_tables"],
        **fixed, "차례 출처": f"책정보 파일({info.parent.name})" if rep["from_info"] else "옛 MD" if rep["old_toc"] else "자동",
        "초": round(time.time() - t), "새 지문": hashlib.sha256(data).hexdigest()}


def pick(out: Path, count: int, target: str) -> list[dict]:
    """진단표에서 고른 책을 나쁜 순서로. 이미 한 책은 빼되, 그 뒤에 책정보 파일을 고쳤으면 다시 한다."""
    diag = latest_diagnosis(out)
    if diag is None:
        raise SystemExit("먼저 진단을 하세요")
    want = {"재생성": (mc.REMAKE, mc.LAYER), "재판독": (mc.REREAD,)}.get(target, WORK)
    root, last, todo = load_settings(out).get("md_dir", ""), last_rows(out), []
    for r in sorted(read_csv(diag), key=lambda r: -float(r["나쁜 점수"] or 0)):
        if r["갈래"] not in want or not r["고름"].strip():
            continue
        done = last.get(f"{root}|{r['MD']}")
        if done and done["판정"] != "실패" and not (NEED_REREAD in done["까닭"] and r["갈래"] in (mc.LAYER, mc.REREAD)):
            info = out / "_책정보" / f"{Path(r['MD']).name.removesuffix('.md')}.txt"
            at = time.mktime(time.strptime(done["시각"], "%Y-%m-%d %H:%M"))
            if not info.exists() or info.stat().st_mtime < at:
                continue
        todo.append((bool(done and done["판정"] == "실패"), r))
    todo = [r for _, r in sorted(todo, key=lambda x: x[0])]          # 실패한 책은 안 한 책 뒤로 — 같은 실패만 되풀이하지 않게
    return todo[:count] if count else todo


def improve(out: Path, count: int = 10, target: str = "모두", workers: int = 1, threads: int = 4) -> None:
    conf = load_settings(out)
    todo = pick(out, count, target)
    (out / STOP).unlink(missing_ok=True)
    if not todo:
        print("고칠 책이 없습니다 — 진단표에서 고른 책을 모두 했습니다", flush=True)
        return
    md_dir, pdf_dir = Path(conf["md_dir"]), Path(conf["pdf_dir"])
    if out in (md_dir, pdf_dir):
        raise SystemExit("결과 폴더가 원본 폴더와 같습니다")
    mins = sum(float(r["예상 분"] or 0) for r in todo) / workers
    print(f"{len(todo)}권을 나쁜 순서로 고칩니다 · 예상 {span(mins)} · 원본 폴더는 바꾸지 않습니다", flush=True)
    if not mp.available():
        print(f"⚠ 띄어쓰기·오독 교정: {NO_PROOF}", flush=True)
    tally: dict[str, int] = {}
    # 일꾼은 열 권마다 새로 띄운다(메모리). max_tasks_per_child 는 쓰지 않는다 — 모두 열 권을 채우면 조용히 멈춘다(파이썬 3.12 결함, 75권이 50권에서 섰다)
    for k in range(0, len(todo), workers * 10):
        with ProcessPoolExecutor(workers, initializer=_limit, initargs=(threads,)) as ex:
            jobs = {ex.submit(improve_one, md_dir, pdf_dir, out, r["MD"], r["PDF"], r["갈래"]): r for r in todo[k:k + workers * 10]}
            for job in as_completed(jobs):
                r = jobs[job]
                try:
                    row = job.result()
                except Exception as e:  # noqa: BLE001 — 한 권이 실패해도 나머지는 한다(점검표에 '실패'로 남고 다음에 다시)
                    row = {"시각": time.strftime("%Y-%m-%d %H:%M"), "MD": r["MD"], "MD 폴더": str(md_dir), "판정": "실패",
                           "까닭": f"{type(e).__name__}: {e}", "방법": r["갈래"]}
                if row is None:
                    tally["멈춤"] = tally.get("멈춤", 0) + 1
                    continue
                for name, cols in ((FIXES, FIX_COLS), (REVIEWS, REVIEW_COLS)):          # 목록은 모든 책을 한 파일에
                    if name in row:
                        put_rows(out / name, cols, (row["MD"], row["MD 폴더"]), row[name])
                append_csv(out / LOG, LOG_COLS, row)
                tally[row["판정"]] = tally.get(row["판정"], 0) + 1
                print(f"[{sum(tally.values())}/{len(todo)}] {row['판정']} · {r['MD']}" + (f" — {row['까닭']}" if row["까닭"] else ""), flush=True)
    (out / STOP).unlink(missing_ok=True)
    print("끝: " + " · ".join(f"{k} {v}권" for k, v in tally.items()), flush=True)
    if tally.get("멈춤"):
        print("멈췄습니다 — 다시 '개선'을 누르면 읽은 쪽 다음부터 이어서 합니다", flush=True)


# ── AI 교정(사용자가 누를 때만) ──────────────────────────────────────────────

def ai_todo(out: Path) -> list[dict]:
    """합격했고, 판독과 견준 뒤 바뀌지 않았고, 아직 묻지 않은 책."""
    import md_swap
    return [r for r in last_rows(out).values() if r["판정"] == "합격" and r["교정"] == "함" and not r.get("AI 교정")
            and (new := work_md(out, r["MD"])).exists() and md_swap.sha(new) == r["새 지문"]]


def ai_page_todo(out: Path) -> list[dict]:
    """글자가 든 PDF 로 만든 책 가운데 표·빠진 줄을 물을 수 있는 책 — 합격했거나 표가 줄어 걸린 책."""
    import md_swap
    return [r for r in last_rows(out).values() if r["교정"] == BORN and not r.get("AI 교정") and raw_file(out, r["MD"]).exists()
            and (r["판정"] == "합격" or r["판정"] == mc.ASK and TABLE_LESS in r["까닭"].split(" · "))
            and (new := work_md(out, r["MD"])).exists() and md_swap.sha(new) == r["새 지문"]]


def _bad_pages(out: Path, row: dict) -> list[dict]:
    import md_pages
    from core import page_store
    old = Path(row["MD 폴더"]) / row["MD"]
    return md_pages.problems(mc.read_md(work_md(out, row["MD"]))[0], page_store.load(raw_file(out, row["MD"]))[0],
                             mc.read_md(old)[0] if old.exists() else "")


def _page_apply(out: Path, row: dict, items: list[dict], got: list[dict]) -> str:
    """고른 줄로 표·문단을 만들어 넣고 목록·점검표를 맞춘다 → 화면에 보일 말."""
    import md_pages
    import md_swap
    path, book = work_md(out, row["MD"]), (row["MD"], row["MD 폴더"])
    if md_swap.sha(path) != row["새 지문"]:
        return "그 사이 새 MD 가 바뀌어 그대로 둠"
    text, style = mc.read_md(path)
    new, done = md_pages.repair(text, items, got)
    why = [w for w in row["까닭"].split(" · ") if w]
    if done:
        data, tmp = mc.to_bytes(new, style), path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        mine = [r for r in read_csv(out / FIXES) if (r["책"], r["MD 폴더"]) == book]
        put_rows(out / FIXES, FIX_COLS, book, mine + [d | {"까닭": "AI 가 줄 번호를 고름 — 글자는 PDF 의 것"} for d in done])
        old = Path(row["MD 폴더"]) / row["MD"]
        if TABLE_LESS in why and old.exists():
            a, b = mc.measure(mc.read_md(old)[0]), mc.measure(new)
            if b["diagrams"] >= a["diagrams"] and b["table_rows"] >= a["table_rows"] * .8:
                why.remove(TABLE_LESS)
    append_csv(out / LOG, LOG_COLS, row | {"AI 교정": time.strftime("%Y-%m-%d %H:%M"), "AI 가 고친 글자": 0, "까닭": " · ".join(why),
                                           "판정": mc.ASK if why else "합격", "새 지문": md_swap.sha(path)})
    tables = sum(d["종류"] == "표" for d in done)
    return f"{len(items)}쪽을 물어 표 {tables}개 · 빠진 줄 {len(done) - tables}개 고침"


def ai_pages(out: Path, count: int = 0) -> None:
    """글자가 든 책의 문제 쪽을 여러 책을 섞어 묻는다. 책의 쪽이 모두 답을 받았을 때만 고친다."""
    import md_pages
    todo = ai_page_todo(out)
    todo = todo[:count] if count else todo
    if not todo:
        return
    books, items = [], []
    for r in todo:
        try:
            found = _bad_pages(out, r)
        except (OSError, ValueError, KeyError) as e:
            print(f"  {r['MD']} — 저장된 판독을 읽을 수 없음 — {type(e).__name__}", flush=True)
            continue
        books.append((r, found, {}))
        items += [(books[-1], x) for x in found]
    asks = md_pages.packs(items)
    print(f"글자가 든 책 {len(books)}권 · 표나 빠진 줄이 있는 {len(items)}쪽을 질문 {len(asks)}번으로 묻습니다 · 그 쪽의 글이 나갑니다", flush=True)
    failed = 0
    with ThreadPoolExecutor(ma.AT_ONCE) as net:
        for k in range(0, len(asks), ma.AT_ONCE):
            if (out / STOP).exists() or failed >= 2:
                break
            for part, job in [(p, net.submit(md_pages.ask, [x for _, x in p])) for p in asks[k:k + ma.AT_ONCE]]:
                try:
                    for (b, x), a in zip(part, job.result()):
                        b[2][x["쪽"]] = a
                    failed = 0
                except RuntimeError as e:
                    failed += 1
                    print(f"  답을 받지 못함 — {e}", flush=True)
    for r, found, got in books:
        full = all(x["쪽"] in got for x in found)
        print(f"  {r['MD']} — " + (_page_apply(out, r, found, [got[x["쪽"]] for x in found]) if full else "답이 덜 와 다음에 다시"), flush=True)


def _suspects(out: Path, rel: str) -> list[dict]:
    saved = json.loads(work_proof(out, rel).read_text(encoding="utf-8"))
    return mp.suspects(mc.read_md(work_md(out, rel))[0], saved["pages"])


def _ai_apply(out: Path, row: dict, picks: list[dict]) -> str:
    """고른 글자를 새 MD 에 넣고 목록·점검표를 맞춘다 → 화면에 보일 말."""
    import md_swap
    path, book = work_md(out, row["MD"]), (row["MD"], row["MD 폴더"])
    if md_swap.sha(path) != row["새 지문"]:
        return "그 사이 새 MD 가 바뀌어 그대로 둠"
    text, style = mc.read_md(path)
    new, done = mp.swap_letters(text, picks)
    if broke := mp.damage(text, new, {"done": done}):
        append_csv(out / LOG, LOG_COLS, row | {"AI 교정": "되돌림: " + " · ".join(broke)})
        return "되돌림 — " + " · ".join(broke)
    if done:
        data, tmp = mc.to_bytes(new, style), path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

        mine = [r for r in read_csv(out / FIXES) if (r["책"], r["MD 폴더"]) == book]
        put_rows(out / FIXES, FIX_COLS, book, mine + done)
    # 물어본 것(글자 수가 같은 한글)은 AI 가 고르지 않았으면 지금 글이 맞다고 본 것 — 사람이 볼 목록에서 뺀다
    left = [r for r in read_csv(out / REVIEWS) if (r["책"], r["MD 폴더"]) == book
            and not (r["종류"] == "글자" and len(r["지금"]) == len(r["판독"])) and (r["종류"] != SUSPECT or r["지금"] in new)]
    put_rows(out / REVIEWS, REVIEW_COLS, book, left)
    append_csv(out / LOG, LOG_COLS, row | {"AI 교정": time.strftime("%Y-%m-%d %H:%M"), "AI 가 고친 글자": len(done), "사람이 볼 말": len(left),
                                           "새 지문": md_swap.sha(path)})
    return f"글자 {len(done)}곳 고침"


def ai_correct(out: Path, count: int = 0) -> None:
    """여러 책의 의심 낱말을 섞어 한 질문을 가득 채워 묻는다. 답이 다 온 책부터 고친다. 멈추면 답이 덜 온 책은 다음에 다시 묻는다."""
    todo = ai_todo(out)
    todo = todo[:count] if count else todo
    (out / STOP).unlink(missing_ok=True)
    if not todo:
        print("AI 교정을 할 책이 없습니다 — 합격한 책 가운데 아직 하지 않은 책만 합니다", flush=True)
        return
    if why := ma.ready():
        raise SystemExit(why)
    print(f"{len(todo)}권의 의심 낱말을 Antigravity 앱에 묻습니다 · 낱말 앞뒤 서른 자쯤만 보냅니다", flush=True)
    books = [{"row": r, "wait": 0, "picks": [], "all": False, "bad": ""} for r in todo]
    queue, asking, finished, asked, failed, again = [], {}, 0, 0, 0, 0

    def finish(b: dict) -> None:
        nonlocal finished, again
        if b["all"] and not b["wait"]:
            b["all"], finished, again = False, finished + 1, again + bool(b["bad"])
            print(f"[{finished}/{len(todo)}] {b['row']['MD']} — {b['bad'] or _ai_apply(out, b['row'], b['picks'])}", flush=True)

    def collect(least: int) -> None:
        """묻고 있는 질문이 least 개보다 적어질 때까지 답을 받는다."""
        nonlocal failed
        while len(asking) >= max(1, least):
            for job in wait(asking, return_when=FIRST_COMPLETED).done:
                part = asking.pop(job)
                try:
                    got, failed = job.result(), 0
                except RuntimeError as e:
                    got, failed = set(), failed + 1
                    for b, _ in part:
                        b["bad"] = f"답을 받지 못해 다음에 다시 — {e}"
                for k, (b, s) in enumerate(part):
                    b["wait"] -= 1
                    if k in got:
                        b["picks"].append(s)
                for b in {id(b): b for b, _ in part}.values():
                    finish(b)

    with ProcessPoolExecutor(1) as cpu, ThreadPoolExecutor(ma.AT_ONCE) as net:
        def send(size: int) -> None:
            nonlocal asked
            part = queue[:size]
            del queue[:size]
            asked += 1
            asking[net.submit(ma.ask, [s for _, s in part])] = part

        for b in books:
            if (out / STOP).exists() or failed >= 2:                              # 잇달아 답이 없으면 사용 한도나 앱 문제 — 더 보내지 않는다
                break
            try:
                items = cpu.submit(_suspects, out, b["row"]["MD"]).result()
            except (OSError, ValueError, KeyError) as e:
                b["bad"], items = f"저장된 판독을 읽을 수 없음 — {type(e).__name__}", []
            b["wait"], b["all"] = len(items), True
            queue += [(b, s) for s in items]
            finish(b)
            while len(queue) >= ma.ASK_SIZE and failed < 2:
                collect(ma.AT_ONCE)
                if failed < 2:
                    send(ma.ASK_SIZE)
        else:
            collect(ma.AT_ONCE)
            if queue and failed < 2:
                send(ma.ASK_SIZE)
        collect(1)
    stopped = (out / STOP).exists()
    (out / STOP).unlink(missing_ok=True)
    print(f"끝: {finished - again}권" + (f" · 다음에 다시 {again}권" if again else "") + f" · 질문 {asked}번" + (" · 멈췄습니다(남은 책은 다시 누르면 이어서 합니다)" if stopped else ""), flush=True)
    if failed >= 2:
        print("⚠ 잇달아 답을 받지 못해 그만두었습니다 — Antigravity 앱의 사용 한도를 확인하고 나중에 다시 누르세요", flush=True)


# ── 3. 교체 ──────────────────────────────────────────────────────────────────

def ready(out: Path) -> list[dict]:
    """교체할 수 있는 책 — 마지막 판정이 합격이고 옛 MD·새 MD 가 판정 때 그대로인 것."""
    import md_swap
    rows = []
    for r in last_rows(out).values():
        old, new = Path(r["MD 폴더"]) / r["MD"], work_md(out, r["MD"])
        if r["판정"] == "합격" and old.exists() and new.exists() and md_swap.sha(old) == r["옛 지문"] and md_swap.sha(new) == r["새 지문"]:
            rows.append(r)
    return rows


def replace(out: Path, names: list[str], stage_root: Path | None = None) -> int:
    """사용자가 고른 책만. → 실패한 권수"""
    import md_swap
    can, failed = {r["MD"]: r for r in ready(out)}, 0
    stage = (stage_root or Path.home() / "Documents") / time.strftime("MD교체전_%Y%m%d_%H%M%S")
    if stage.drive.upper() != "C:":
        raise SystemExit(f"옛 MD 사본은 C: 에만 둡니다: {stage}")
    for n, name in enumerate(names, 1):
        r = can.get(name)
        log = {**(r or {}), "MD": name, "시각": time.strftime("%Y-%m-%d %H:%M")}
        removed, locked = 0, []
        try:
            if r is None:
                raise md_swap.SwapError("합격한 책이 아니거나, 판정한 뒤에 파일이 바뀌었습니다")
            got = md_swap.swap(Path(r["MD 폴더"]) / name, work_md(out, name), r["옛 지문"], r["새 지문"], stage / str(n))
            removed, locked = cleanup_book(out, name)
            log |= {"결과": "교체", "까닭": "", "휴지통의 옛 MD 이름": got["copy"], "휴지통 파일": got["bin"]}
        except (md_swap.SwapError, OSError) as e:
            failed += 1
            log |= {"결과": "교체 안 함", "까닭": str(e)}
        append_csv(out / SWAPS, SWAP_COLS, log)
        extra = f" — {log['까닭']}" if log["까닭"] else ""
        if log["결과"] == "교체" and removed:
            extra += f" (작업 파일 {removed}개 정리)"
        print(f"[{n}/{len(names)}] {log['결과']} · {name}{extra}", flush=True)
        if log["결과"] == "교체" and locked:
            print(f"⚠ 정리 못 한 임시 파일: {', '.join(locked)}", flush=True)
    for d in sorted(stage.glob("*"), reverse=True) if stage.exists() else []:
        if not any(d.iterdir()):
            d.rmdir()
    if stage.exists() and not any(stage.iterdir()):
        stage.rmdir()
    print(f"끝: 교체 {len(names) - failed}권 · 교체 안 함 {failed}권", flush=True)
    return failed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MD 일괄 개선 도구")
    ap.add_argument("일", choices=["진단", "개선", "AI교정", "교체"])
    ap.add_argument("--md", type=Path)
    ap.add_argument("--pdf", type=Path)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--권수", type=int, default=10, help="0 이면 고른 책 모두")
    ap.add_argument("--대상", choices=["모두", "재생성", "재판독"], default="모두")
    ap.add_argument("--동시", type=int, default=1)
    ap.add_argument("--스레드", type=int, default=4)
    ap.add_argument("--목록", type=Path)
    a = ap.parse_args(argv)
    logging.disable(logging.WARNING)
    out = a.out.resolve()
    if a.일 == "진단":
        if a.md is None or not a.md.is_dir():
            raise SystemExit("MD 폴더를 지정하세요(--md)")
        pdf = a.pdf or a.md
        if not pdf.is_dir():
            raise SystemExit(f"PDF 폴더가 없습니다: {pdf}")
        diagnose(a.md.resolve(), pdf.resolve(), out)
        return 0
    with Lock(out):
        if a.일 == "개선":
            improve(out, a.권수, a.대상, max(1, a.동시), max(1, a.스레드))
            return 0
        if a.일 == "AI교정":
            if ai_page_todo(out):
                (out / STOP).unlink(missing_ok=True)
                if why := ma.ready():
                    raise SystemExit(why)
                ai_pages(out, a.권수)
            if not (out / STOP).exists():
                ai_correct(out, a.권수)
            (out / STOP).unlink(missing_ok=True)
            return 0
        if a.목록 is None:
            raise SystemExit("교체할 책 목록 파일을 지정하세요(--목록)")
        names = [x for x in a.목록.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
        failed = replace(out, names)
        listing = a.목록.resolve()
        if listing.name == "_교체할책.txt" and listing.parent in (out, out / WORK_DIR):
            listing.unlink(missing_ok=True)
            _prune_empty(listing.parent, out)
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
