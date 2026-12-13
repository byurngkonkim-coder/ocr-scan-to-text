"""② 일괄 처리 — 입력 폴더 목록과 백그라운드 대기열.

화면(브라우저)과 분리된 작업 스레드들이 대기열을 처리한다. 브라우저를 닫아도
처리는 계속되고, 화면은 주기적으로 status_html() 을 읽어 보여 준다.
처리 자체는 ① 탭의 '전체 처리'(ocr_gradio.process_full)를 그대로 재사용하므로 디지털 판별,
깨진 쪽 다시 읽기, 정제, 부속물 삭제, 02_결과 저장, 처리 기록이 모두 같다.

동시에 config batch_workers(기본 2)개 파일을 처리한다. 그래서 정제 보고서는 실행마다 따로
받고(iter_clean report_out), 처리 기록·사용량 파일은 잠금으로, PyMuPDF 추출은 한 번에 하나로
보호한다. ① 탭에서 직접 처리 중이면(direct_running) 그 처리가 끝날 때까지 새 파일을 시작하지 않는다.
"""
from __future__ import annotations

import contextvars
import html
import itertools
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

INPUT_DIR = Path(__file__).resolve().parent.parent / "01_입력"   # 기본값 — ② 탭에서 다른 폴더로 바꿀 수 있다
_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".txt"}   # .txt 는 OCR 없이 문장 정제만
_PARTIAL_RE = re.compile(r"_(?:정제중|OCR중)(?:_\d{8}_\d{6}(?:_\d+)?)?$|_미완$")   # 중간 저장분·앞부분만 읽은 결과
# process_full 위치 인자(lang, fmt, no_preprocess, no_fallback, …) 중 no_fallback 자리.
# 일괄 처리는 로컬 전용 — API 요금은 최소화(사용자 설계원칙 2026-10-18)
NO_FALLBACK_ARG = 3
LLM_CORRECT_ARG = 5   # L3 쪽마다 교정(Claude 유료) 자리 — 일괄에서는 끈다


@dataclass
class Job:
    path: Path
    args: tuple          # process_full 의 파일 다음 위치 인자들(lang … vision_first_str)
    kwargs: dict         # cleanup, front_matter
    state: str = "대기"   # 대기 | 처리 중 | 완료 | 실패 | 중단 | 취소
    detail: str = ""
    result: str = ""
    started: float = 0.0
    ended: float = 0.0
    cancel: bool = False  # '중단'을 누른 작업 — 곧바로 다시 제출해 전체 중단 표시가 풀려도 멈춘다
    id: int = field(default_factory=lambda: next(_ids))   # ② 대기열 체크 목록에서 고르는 값


_ids = itertools.count(1)
_ICON = {"대기": "·", "처리 중": "⏳", "완료": "✅", "실패": "❌", "중단": "■", "취소": "–"}
_lock = threading.Lock()
_jobs: list[Job] = []
_stop = threading.Event()
_workers: list[threading.Thread] = []
_END = object()
direct_running = threading.Event()   # ① 탭에서 직접 처리 중


# ── 대기열 ─────────────────────────────────────────────────────────────────────

def busy() -> bool:
    with _lock:
        return any(j.state in ("대기", "처리 중") for j in _jobs)


def submit(paths, args: tuple, kwargs: dict) -> int:
    """파일들을 대기열 끝에 넣고 작업 스레드를 띄운다. 이미 대기·처리 중인 파일은 건너뛴다."""
    args = tuple(args)
    if len(args) > NO_FALLBACK_ARG:   # 일괄은 로컬 전용 — 저신뢰 쪽도 API 로 다시 읽지 않고 '검토 필요'로 남긴다
        args = (*args[:NO_FALLBACK_ARG], True, *args[NO_FALLBACK_ARG + 1:])
    if len(args) > LLM_CORRECT_ARG:   # ① 고급 설정에서 켠 유료 L3 교정도 따라오지 않게
        args = (*args[:LLM_CORRECT_ARG], False, *args[LLM_CORRECT_ARG + 1:])
    added = 0
    with _lock:
        active = {j.path for j in _jobs if j.state in ("대기", "처리 중") and not j.cancel}
        for p in map(Path, paths):
            if p not in active:
                _jobs.append(Job(p, tuple(args), dict(kwargs)))
                active.add(p)          # 한 번에 같은 파일을 두 번 넘겨도 한 번만
                added += 1
        if added:
            _start_workers()
    return added


def _start_workers() -> None:
    """잠금 안에서 부른다 — 전체 중단 표시를 풀고 할 일 수만큼(최대 batch_workers) 작업자를 띄운다.
    할 일 = 대기 + 처리 중 — 대기만 세면 한 건 처리 중에 넣은 파일이 빈 작업자 자리가 있어도 차례로 밀렸다."""
    from core import config
    _stop.clear()
    _workers[:] = [w for w in _workers if w.is_alive()]
    need = sum(j.state in ("대기", "처리 중") for j in _jobs)
    while len(_workers) < min(config.get_batch_workers(), need):
        w = threading.Thread(target=_run, daemon=True, name=f"batch-runner-{len(_workers) + 1}")
        _workers.append(w)
        w.start()


# ── 대기열 조작 (② 탭 대기열 체크 목록, intent 2026-10-24) ──────────────────────
# 작업자는 _jobs 에서 앞쪽 '대기'부터 가져가므로, 순서 조작은 '대기' 항목끼리의 순서만 바꾼다.

def cancel(ids) -> int:
    """고른 항목만 취소 — 대기는 '취소', 처리 중은 그 파일만 중단."""
    ids, n = set(ids), 0
    with _lock:
        for j in _jobs:
            if j.id not in ids:
                continue
            if j.state == "대기":
                j.state, n = "취소", n + 1
            elif j.state == "처리 중" and not j.cancel:
                j.cancel, n = True, n + 1
    return n


def to_front(ids) -> int:
    """고른 대기 항목을 다음 차례로 — 고른 것끼리의 순서는 유지."""
    ids = set(ids)
    with _lock:
        picked = [j for j in _jobs if j.id in ids and j.state == "대기"]
        rest = [j for j in _jobs if j not in picked]
        at = next((i for i, j in enumerate(rest) if j.state == "대기"), len(rest))
        _jobs[:] = rest[:at] + picked + rest[at:]
    return len(picked)


def move(ids, step: int) -> int:
    """고른 대기 항목을 대기 항목 사이에서 한 칸 위(step=-1)·아래(+1)로."""
    ids, n = set(ids), 0
    with _lock:
        slots = [i for i, j in enumerate(_jobs) if j.state == "대기"]
        order = [_jobs[i] for i in slots]
        rng = range(1, len(order)) if step < 0 else range(len(order) - 2, -1, -1)
        for k in rng:
            o = k + step
            if order[k].id in ids and order[o].id not in ids:
                order[k], order[o] = order[o], order[k]
                n += 1
        for i, j in zip(slots, order):
            _jobs[i] = j
    return n


def retry(ids) -> int:
    """고른 실패·취소·중단 항목을 같은 설정으로 대기열 끝에 다시 넣는다(이미 대기·처리 중인 파일은 건너뜀)."""
    ids, n = set(ids), 0
    with _lock:
        active = {j.path for j in _jobs if j.state in ("대기", "처리 중") and not j.cancel}
        for j in [j for j in _jobs if j.id in ids and j.state in ("실패", "취소", "중단")]:
            if j.path in active:
                continue
            _jobs.remove(j)
            _jobs.append(Job(j.path, j.args, j.kwargs))
            active.add(j.path)
            n += 1
        if n:
            _start_workers()
    return n


def queue_choices() -> list[tuple[str, int]]:
    """대기열 체크 목록 — (표시 문구, 작업 id). 표시가 같으면 화면을 다시 그리지 않는다."""
    with _lock:
        jobs = list(_jobs)
    order = itertools.count(1)
    return [(f"{_ICON.get(j.state, '')} {j.state}"
             + (f" {next(order)}번째" if j.state == "대기" else "")
             + f" · {j.path.name}" + _job_note(j), j.id) for j in jobs]


def _job_note(j: Job) -> str:
    """대기열 한 줄 뒤에 붙는 진행·결과 — 목록 하나로 상태를 다 보여 준다(예전엔 아래 표에 따로 있어
    같은 파일이 두 번 보였다). 처리 중의 걸린 시간은 넣지 않는다 — 넣으면 3초마다 목록을 다시 그린다."""
    note = j.result if j.state == "완료" else j.detail
    if j.state == "완료" and j.detail:
        note = f"⚠ {j.detail} · {j.result}"
    took = f" · {_fmt_sec(j.ended - j.started)}" if j.started and j.ended else ""
    return took + (f" — {note[:140]}" if note else "")


def summary_html() -> str:
    """대기열 위 한 줄 요약 — 파일별 상태는 대기열 목록(queue_choices)에 있다."""
    with _lock:
        jobs = list(_jobs)
    if not jobs:
        return ('<div class="note info">대기열이 비어 있습니다. 왼쪽 목록에서 파일을 고르고'
                ' <b>선택 파일 일괄 처리</b>를 누르세요.</div>')
    from core import config
    done = sum(j.state in ("완료", "실패", "중단", "취소") for j in jobs)
    # 파일 이름은 바로 아래 목록에 있다 — 여기는 건수와 가장 오래 걸린 시간만(이름까지 넣으면 좁은 칸에서 4줄로 접힌다)
    started = [j.started for j in jobs if j.state == "처리 중" and j.started]
    running = f"{len(started)}건 · {_fmt_sec(time.time() - min(started))}" if started else ""
    hold = (" · ① 탭 처리가 끝나면 다음 파일을 시작합니다"
            if direct_running.is_set() and any(j.state == "대기" for j in jobs) else "")
    return (f"<div><b>대기열 {done}/{len(jobs)}</b> 끝남 · 동시 {config.get_batch_workers()}건"
            + (f" · 처리 중 {running}" if running else "")
            + f" — 브라우저를 닫아도 처리는 계속됩니다.{hold}</div>")


def stop() -> None:
    """처리 중인 파일을 멈추고 남은 대기를 취소한다(이미 정제된 구간은 02_결과 *_정제중 에 남음)."""
    with _lock:   # 표시도 잠금 안에서 — 밖에서 먼저 세우면 막 넣은 새 파일까지 '취소'로 바뀌었다
        _stop.set()
        for j in _jobs:
            if j.state == "대기":
                j.state = "취소"
            elif j.state == "처리 중":
                j.cancel = True


def clear_finished() -> None:
    with _lock:
        _jobs[:] = [j for j in _jobs if j.state in ("대기", "처리 중")]


def _claim_job() -> Job | None:
    """다음 대기 파일을 '처리 중'으로 바꿔 가져온다 — 작업자 둘이 같은 파일을 잡지 않게 잠금 안에서."""
    with _lock:
        # 같은 파일이 아직 처리 중이면(취소 직후 다시 넣은 경우) 그 파일은 건너뛴다 — 둘이 같은 결과 파일을 쓴다
        running = {j.path for j in _jobs if j.state == "처리 중"}
        job = None if _stop.is_set() else next(
            (j for j in _jobs if j.state == "대기" and j.path not in running), None)
        if job is not None:
            job.state, job.started = "처리 중", time.time()
        else:
            # 할 일이 없어 끝나는 작업자는 잠금 안에서 명단에서 빠진다 — 끝나기 직전(is_alive=True)에
            # submit 이 '살아 있는 작업자'로 세어 새 작업자를 안 띄우면 새 작업이 영원히 '대기'였다(감사 24번)
            me = threading.current_thread()
            _workers[:] = [w for w in _workers if w is not me]
        return job


def _run() -> None:
    try:
        _work()
    finally:
        # 전체 중단으로 빠져나갈 때도 명단에서 뺀다 — _claim_job 을 거치지 않고 끝나면 '살아 있는 작업자'로
        # 남아, 끝나기 직전에 넣은 파일에 새 작업자가 안 떠 영원히 '대기'였다(Gemini 검토 2026-12-13)
        me = threading.current_thread()
        with _lock:
            _workers[:] = [w for w in _workers if w is not me]


def _work() -> None:
    from ocr_gradio import process_full     # 순환 import 방지 — 실행 시점에 가져온다
    from core import config
    while not _stop.is_set():
        while direct_running.is_set() and not _stop.is_set():
            time.sleep(2)                   # ① 탭 처리가 끝나기를 기다린다
        job = _claim_job()
        if job is None:
            break
        last = None
        ctx = contextvars.copy_context()   # 작업마다 따로 — 시작 때 여백 설정을 고정(config.pin_margin)
        ctx.run(config.pin_margin)
        try:
            gen = process_full(SimpleNamespace(name=str(job.path)), *job.args,
                               progress=lambda *a, **k: None, **job.kwargs)
            for last in iter(lambda: ctx.run(next, gen, _END), _END):
                if _stop.is_set() or job.cancel:
                    gen.close()
                    job.state = "중단"
                    break
                job.detail = _last_line(last[1])
            else:
                job.result = str(last[3]) if last and last[3] else ""
                head = str(last[1]).splitlines()[0] if last and last[1] else ""
                if job.result and head.startswith("⚠ 부분 저장"):   # 쪽 그리기 실패로 앞부분만 저장
                    job.state, job.detail = "실패", "부분 저장 — " + head.split("  |  ")[1]
                    job.ended = time.time()
                    continue
                if not job.result:
                    job.detail = _last_line(last[1]) if last else "결과 없음"
                else:   # 정제 강등 안내만 남긴다 — '완료'만 보이면 정제가 안 된 것을 모른다(2026-10-13)
                    job.detail = next((ln.strip(" ⚠️") for ln in str(last[1]).splitlines()
                                       if "문장 정제 미적용" in ln), "")
                    _auto_fix(job)        # 조사 계열 OCR 혼동 — 의심 목록보다 먼저(고친 것은 목록에 안 남게)
                    _save_suspects(job)   # '완료' 전에 — 완료로 보이는데 목록이 아직 없는 틈을 없앤다
                    _note_review(job)
                job.state = "완료" if job.result else "실패"
        except Exception as e:   # 한 파일의 실패가 대기열 전체를 멈추지 않게
            job.state, job.detail = "실패", f"{type(e).__name__}: {e}"
        job.ended = time.time()


def _auto_fix(job: Job) -> None:
    """결과의 조사 계열 OCR 혼동(힘올→힘을)만 본문에 바로 고친다 — ocr_typos.AUTO_FIX(사용자 결정 2026-11-06).
    한 글자를 한 글자로 바꾸므로 글자 수가 그대로여야 한다. 아니면 쓰지 않는다. 실패해도 작업은 '완료'."""
    import os
    from core import ocr_typos, typo_suspects
    path = Path(job.result)
    if path.suffix.lower() not in (".txt", ".md") or not path.is_file():
        return
    try:
        src = path.read_text(encoding="utf-8")
        with typo_suspects._lock:
            new, n = ocr_typos.auto_fix(src)
        if not n or len(new) != len(src):
            return
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, path)
    except Exception as e:
        job.detail = " · ".join(filter(None, [job.detail, f"조사 자동 교정 실패: {type(e).__name__}"]))
        return
    job.detail = " · ".join(filter(None, [job.detail, f"조사 자동 교정 {n}곳"]))


def _save_suspects(job: Job) -> None:
    """결과 txt 의 의심 목록(Kiwi 오타 후보)을 02_결과/_의심목록/ 에 남긴다 — 본문은 바꾸지 않는다.
    목록을 못 만들어도 결과는 이미 저장됐으므로 작업은 '완료' 그대로 둔다."""
    from core import typo_suspects
    path = Path(job.result)
    # .md 도 — 텍스트 레이어 PDF 결과가 .md 로 나와 의심 목록이 빠졌다(2026-11-06 3권). 목록은 읽기만 한다
    if path.suffix.lower() not in (".txt", ".md") or not path.is_file():
        return
    try:
        _, n = typo_suspects.save(path)
    except Exception as e:
        job.detail = " · ".join(filter(None, [job.detail, f"의심 목록 실패: {type(e).__name__}"]))
        return
    if n:
        job.detail = " · ".join(filter(None, [job.detail, f"의심 {n}곳 — ④ 의심 목록에서 확인"]))


def _note_review(job: Job) -> None:
    """처리 중 남긴 검수기록(02_결과/_검수기록/)이 있으면 상세에 알린다."""
    from core import review_log
    if job.result and review_log.path_for(Path(job.result)).is_file():
        job.detail = " · ".join(filter(None, [job.detail, f"검수기록: {review_log.SUBDIR}/{Path(job.result).stem}.txt"]))


def _last_line(text) -> str:
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


# ── 입력 폴더 목록 ─────────────────────────────────────────────────────────────

_info_cache: dict[tuple, tuple[int | None, str]] = {}


def _file_kind(path: Path) -> tuple[int | None, str]:
    """(쪽수, 종류) — (경로, 수정시각, 크기)로 캐시한다.
    PDF 는 쪽수만 센다. 스캔·디지털 판정(책 전체 글자 분석, 권당 0.2~2초)은 처리할 때 한다 —
    목록에서 하면 533권 폴더의 첫 목록이 몇 분 걸렸다(2026-11-11)."""
    st = path.stat()
    key = (str(path), st.st_mtime, st.st_size)
    if key in _info_cache:
        return _info_cache[key]
    if path.suffix.lower() == ".txt":
        res = (None, "텍스트(정제만)")
    elif path.suffix.lower() != ".pdf":
        from core import pdf_splitter
        try:
            res = (len(pdf_splitter.load_image(path)), "이미지")   # 다중 페이지 TIFF 는 쪽 수 그대로
        except Exception:
            res = (None, "이미지")
    else:
        try:
            import pymupdf
            with pymupdf.open(path) as doc:
                res = (doc.page_count, "PDF")
        except Exception:   # 열 수 없는 PDF 도 목록에는 보인다 — 처리 때 사유가 드러난다
            res = (None, "PDF")
    _info_cache[key] = res
    return res


def _done_names(results_dir: Path) -> tuple[set[str], list[str]]:
    from core import storage_manager
    hist = {e.get("original_name", "") for e in storage_manager.load_history()}
    # 끊기거나 실패한 실행의 중간 저장분('…_정제중.txt'·'…_OCR중_시각.txt')은 결과가 아니다 —
    # 실패 6건이 빈 '_정제중' 파일 때문에 '완료'로 보였다(2026-10-17)
    outs = [p.name for p in results_dir.iterdir()
            if p.is_file() and not _PARTIAL_RE.search(p.stem)] if results_dir.exists() else []
    return hist, outs


def list_inputs(results_dir: Path, input_dir: Path | None = None) -> list[dict]:
    """입력 폴더 파일 목록 — 이름순. 처리 여부는 처리 기록 원본명 또는 02_결과 파일명으로 판정."""
    input_dir = input_dir or INPUT_DIR
    if not input_dir.is_dir():
        return []
    hist, outs = _done_names(results_dir)
    out_stems = {re.sub(r"^\d{8}_\d{6}_", "", Path(o).stem) for o in outs}
    with _lock:
        queued = {j.path.name: j.state for j in _jobs if j.state in ("대기", "처리 중")}
    rows = []
    for p in sorted(input_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in _EXTS:
            continue
        pages, kind = _file_kind(p)
        # 결과 이름 '{시각}_{원본명}.확장자' 의 원본명과 정확히 같을 때만 — 부분 일치는 '경영.pdf' 를
        # '…_경영전략.txt' 때문에 완료로 보이게 했다
        done = p.name in hist or p.stem in out_stems
        rows.append({"name": p.name, "path": p, "pages": pages, "kind": kind,
                     "status": queued.get(p.name) or ("완료" if done else "미처리")})
    return rows


def choice_label(r: dict) -> str:
    pages = f"{r['pages']}쪽" if r["pages"] else "쪽수 ?"
    mark = {"완료": "✅ 완료", "미처리": "미처리"}.get(r["status"], f"⏳ {r['status']}")
    return f"{r['name']}  ·  {pages}  ·  {r['kind']}  ·  {mark}"


# ── 화면용 상태 ────────────────────────────────────────────────────────────────

def _fmt_sec(sec: float) -> str:
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}시간 {m}분" if h else f"{m}분 {s}초"


def status_html() -> str:
    with _lock:
        jobs = list(_jobs)
    if not jobs:
        return ('<div class="note info">대기열이 비어 있습니다. 위 목록에서 파일을 고르고'
                ' <b>선택 처리</b>를 누르세요. 처리는 ① 탭의 처리 방식 설정을 따릅니다.</div>')
    done = sum(j.state in ("완료", "실패", "중단", "취소") for j in jobs)
    now = time.time()
    icon = _ICON
    rows = []
    for j in jobs:
        took = ""
        if j.started:
            took = _fmt_sec((j.ended or now) - j.started)
        note = j.result if j.state == "완료" else j.detail
        if j.state == "완료" and j.detail:
            note = f"⚠ {j.detail} · {j.result}"
        rows.append(f"<tr><td>{icon.get(j.state, '')} {j.state}</td><td>{html.escape(j.path.name)}</td>"
                    f"<td>{took}</td><td style='color:#6f6962'>{html.escape((note or '')[:140])}</td></tr>")
    from core import config
    waiting = any(j.state == "대기" for j in jobs)
    hold = " · ① 탭 처리가 끝나면 다음 파일을 시작합니다" if direct_running.is_set() and waiting else ""
    return (f"<div><b>대기열 {done}/{len(jobs)}</b> 끝남 · 동시 {config.get_batch_workers()}건"
            f" — 브라우저를 닫아도 처리는 계속됩니다.{hold}</div>"
            "<table style='width:100%;font-size:0.9rem'><tr><th>상태</th><th>파일</th><th>걸린 시간</th>"
            "<th>진행·결과</th></tr>" + "".join(rows) + "</table>")
