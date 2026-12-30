"""판독 원문이 없는 옛 책을 원본 PDF 에서 다시 읽어 MD 를 새로 만든다 — 결과와 점검표는 improve_md.py 와 같다.

읽은 쪽은 새폴더/_판독중/이름.json 에 5쪽마다 저장한다. 멈췄다 다시 실행하면 읽은 쪽 다음부터 이어서 한다.
새폴더에 `_멈춤` 파일을 만들면 지금 읽는 쪽까지만 하고 멈춘다. 유료 Vision 은 쓰지 않는다.

사용(engine 폴더에서):
    venv/Scripts/python.exe -X utf8 tools/reread_pdf.py 목록.tsv PDF폴더 옛폴더 새폴더 [동시=4] [책당 스레드=2]
    목록.tsv: 한 줄에 'MD 이름<탭>PDF 이름'(확장자 없이)
"""
from __future__ import annotations

import csv
import logging
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import improve_md as im  # noqa: E402

SAVE_EVERY = 5
STOP = "_멈춤"


def _limit_threads(threads: int) -> None:
    """책마다 글자 인식 엔진의 스레드 수를 묶는다 — 묶지 않으면 책마다 모든 코어를 잡아 서로 느려진다.

    프로세스 우선순위는 낮추지 않는다: 다른 OCR 이 도는 PC 에서 36분 동안 10쪽도 못 읽었다(보통 우선순위는 쪽당 9초,
    2026-12-27 실측).
    """
    import os
    os.environ["OCR_INTRA_THREADS"] = str(threads)
    logging.disable(logging.WARNING)
    import rapidocr
    real = rapidocr.RapidOCR
    rapidocr.RapidOCR = lambda *a, params=None, **k: real(
        *a, params={**(params or {}), "EngineConfig.onnxruntime.intra_op_num_threads": threads}, **k)


def read_pages(pdf: Path, saved: Path, stop: Path) -> tuple[list, dict] | None:
    """PDF 를 쪽마다 판독 — saved 에 있는 쪽 다음부터. stop 파일이 생기면 저장하고 None."""
    import ocr_gradio as og
    from core import page_store, pdf_text_layer
    pages, meta = page_store.load(saved) if saved.exists() else ([], {})
    if not pages and pdf_text_layer.is_available() and (i := pdf_text_layer.analyze(pdf, repair=True)) and i.is_digital:
        raise ValueError("글자가 들어 있는 PDF — 판독하지 않고 프로그램에서 처리하는 편이 정확함")
    notes: list[str] = []
    start = len(pages) + 1
    total, images = og._page_plan(pdf, start_page=start, notes=notes)
    meta = meta or {"source": pdf.name, "total_pages": total,
                    "options": {"cleanup": True, "front_matter": False, "llm_correct": False}, "notes": notes}
    if start <= total:
        for n, img in images:
            try:
                page = og._process_page(img, n, "kor+eng", False, True, False, False, 0, correct=False)[0]
            except Exception as e:  # noqa: BLE001 — 한 쪽 때문에 책 전체를 버리지 않는다(검토 필요로 남음)
                page = og._failed_page(n, f"처리 오류: {e}")[0]
            pages.append(page)
            halt = stop.exists()
            if halt or n % SAVE_EVERY == 0 or n == total:
                page_store.save(saved, pages, meta)
            if halt and n < total:
                return None
    if len(pages) != total:
        raise ValueError(f"읽은 쪽 {len(pages)} / 전체 {total} — 다시 실행하면 이어서 읽음")
    return pages, meta


def one(stem: str, pdf: Path, old_dir: Path, new_dir: Path) -> list | None:
    from core import storage_manager
    if (new_dir / STOP).exists():       # 아직 시작하지 않은 책
        return None
    t = time.time()
    saved = new_dir / "_판독중" / f"{stem}.json"
    got = read_pages(pdf, saved, new_dir / STOP)
    if got is None:
        return None
    # 방금 읽은 쪽으로 만든다 — 보관소(storage/uploads)에 옛 판독 원문이 있으면 그것을 쓰게 되어 다시 읽은 것이 헛일이 됐다
    # (93권 중 52권, 2026-12-27). 보관소는 여기서 바꾸지 않는다: 합격한 책을 덮어쓸 때 백업하고 함께 바꾼다
    storage_manager.page_file_path = lambda *_: saved
    row = im.one(stem, old_dir, new_dir)
    failed = sum(1 for p in got[0] if "처리 오류" in (p.review_reason or ""))
    if failed:
        row[1], row[2] = "확인 필요", " · ".join(x for x in (row[2], f"읽지 못한 쪽 {failed}") if x)
    row[-1] = round(time.time() - t)
    return row


def main(names: Path, pdf_dir: Path, old_dir: Path, new_dir: Path, workers: int = 4, threads: int = 2) -> None:
    if new_dir.resolve() == old_dir.resolve():
        raise SystemExit("새 폴더가 옛 폴더와 같습니다 — 옛 MD 를 덮어쓰지 않습니다")
    (new_dir / "_판독중").mkdir(parents=True, exist_ok=True)
    done, log = im.done_in(new_dir), new_dir / im.LOG
    books = [ln.split("\t") for ln in names.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    todo = [(s, p) for s, p in books if s not in done]
    with ProcessPoolExecutor(workers, initializer=_limit_threads, initargs=(threads,), max_tasks_per_child=1) as ex:
        jobs = {ex.submit(one, s, pdf_dir / f"{p}.pdf", old_dir, new_dir): s for s, p in todo}
        for job in as_completed(jobs):
            try:
                row = job.result()
            except Exception as e:  # noqa: BLE001 — 한 권이 실패해도 나머지는 한다
                row = [jobs[job], "실패", f"{type(e).__name__}: {e}"] + [""] * 8
            if row is None:
                print("멈춤", jobs[job], flush=True)
                continue
            new = not log.exists()
            with log.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
                csv.writer(f).writerows(([im.COLS] if new else []) + [row])
            print(time.strftime("%m-%d %H:%M"), row, flush=True)
    print("끝", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(*(Path(x) for x in a[:4]), *(int(x) for x in a[4:6]))
