"""이미 만든 MD 를 지금 규칙으로 다시 만들기 — 여러 권을 묶음으로 나눠 새 폴더에 쓴다(옛 MD 는 그대로).

판독 원문(storage/uploads/이름_쪽원문.json)이 있는 책만 한다. 한 권씩 하는 일은 tools/reprocess_book.py 와 같고,
표·도식 보강은 02_결과/_재처리/_표도식 보관분을 다시 끼운다. 책마다 옛 MD 와 견준 점검 결과를 새 폴더의
_점검표.csv 에 한 줄씩 남긴다. 멈췄다 다시 실행하면 안 한 책부터 이어서 한다.

사용(engine 폴더에서):
    venv/Scripts/python.exe -X utf8 tools/improve_md.py 목록.txt 옛폴더 새폴더 [권수=30] [동시=3]
    목록.txt: 한 줄에 MD 이름 하나(.md 없이)
"""
from __future__ import annotations

import csv
import logging
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import reprocess_book as rb  # noqa: E402

LOG = "_점검표.csv"
COLS = ["MD 이름", "판정", "까닭", "제목 전", "제목 후", "빈 괄호 전", "빈 괄호 후", "본문 글자 전", "본문 글자 후", "사라진 문장 끝", "초"]


def measure(text: str) -> dict:
    """제목·빈 괄호·본문 글자 수(머리 정보·쪽 표지·표 줄은 뺀다)."""
    body = re.sub(r'(?m)^(> .*|\[p\.\d+\]|\|.*)$', '', text)
    return {"heads": len(re.findall(r'(?m)^#{1,6} (?!차례)', text)), "empty": len(re.findall(r'\(\s*\)', body)),
            "chars": len(re.findall(r'[가-힣A-Za-z]', body))}


def lost_ends(old: str, new: str) -> list[str]:
    """옛 글에는 있는데 새 글에 없는 문단의 끝말('…훼손하기 때문이다.'). 글자 총량으로는 드러나지 않는 손실을 찾는다."""
    han = lambda s: re.sub(r'[^가-힣]', '', s)
    all_new, out = han(new), []
    for par in re.split(r'\n\s*\n', re.sub(r'(?m)^(> .*|\[p\.\d+\]|\|.*|#.*)$', '', old)):
        if re.search(r'[가-힣][.!?]["”’)]*\s*$', par) and len(tail := han(par)[-8:]) == 8 and tail not in all_new:
            if tail[:5] in all_new:                  # 앞은 있는데 끝만 없다(글자를 고친 곳은 대개 앞도 다르다)
                out.append(tail)
    return out


def verdict(old: dict, new: dict, quality: dict | None = None, lost: int = 0) -> str:
    """옛 MD 보다 나빠진 까닭 — 없으면 빈 글(합격)."""
    why = []
    if new["heads"] < old["heads"] * .97:
        why.append("제목 줄어듦")
    if new["empty"] > old["empty"]:
        why.append("빈 괄호 늘어남")
    if new["chars"] < old["chars"] * .97:
        why.append("본문 3% 넘게 줄어듦")
    if lost > max(3, old.get("ends", 0) * .005):
        why.append("문장 끝 사라짐")
    if quality and not quality["ok"]:
        why.append("제목 순서·자리 점검 불합격")
    return " · ".join(why)


def one(stem: str, src_dir: Path, new_dir: Path) -> list:
    """한 권 → 점검표 한 줄. 다 만든 뒤에만 새 폴더로 옮긴다(중간에 멈춘 파일이 끝난 책으로 보이지 않게)."""
    from core import figure_enrich, storage_manager
    logging.disable(logging.WARNING)
    figure_enrich.CACHE_DIR = rb.OUT_DIR / "_표도식"
    t = time.time()
    if not storage_manager.page_file_path(src_dir / f"{stem}.md").exists():
        return [stem, "건너뜀", "판독 원문 없음"] + [""] * 7 + [0]
    out, rep = rb.reprocess(stem, src_dir, new_dir / "_작업중")
    a, b = (src_dir / f"{stem}.md").read_text(encoding="utf-8"), out.read_text(encoding="utf-8")
    old, new, lost = measure(a), measure(b), lost_ends(a, b)
    old["ends"] = len(re.findall(r'[가-힣][.!?]["”’)]*\s*\n\s*\n', a))
    os.replace(out, new_dir / out.name)
    why = verdict(old, new, rep["quality"], len(lost))
    return [stem, "확인 필요" if why else "합격", why, old["heads"], new["heads"], old["empty"], new["empty"],
            old["chars"], new["chars"], len(lost), round(time.time() - t)]


def done_in(new_dir: Path) -> set[str]:
    log = new_dir / LOG
    if not log.exists():
        return set()
    with log.open(encoding="utf-8-sig", newline="") as f:
        return {r["MD 이름"] for r in csv.DictReader(f) if r["판정"] != "실패"}


def main(names: Path, src_dir: Path, new_dir: Path, count: int = 30, workers: int = 3) -> None:
    if new_dir.resolve() == src_dir.resolve():
        raise SystemExit("새 폴더가 옛 폴더와 같습니다 — 옛 MD 를 덮어쓰지 않습니다")
    new_dir.mkdir(parents=True, exist_ok=True)
    done = done_in(new_dir)
    todo = [s for s in names.read_text(encoding="utf-8-sig").splitlines() if s.strip() and s not in done]
    batch, log = todo[:count], new_dir / LOG
    with ProcessPoolExecutor(workers) as ex:
        jobs = {ex.submit(one, s, src_dir, new_dir): s for s in batch}
        for job in as_completed(jobs):
            try:
                row = job.result()
            except Exception as e:  # noqa: BLE001 — 한 권이 실패해도 나머지는 한다(점검표에 '실패'로 남고 다음에 다시)
                row = [jobs[job], "실패", f"{type(e).__name__}: {e}"] + [""] * 8
            new = not log.exists()
            with log.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerows(([COLS] if new else []) + [row])
            print(row, flush=True)
    print(f"이번 묶음 {len(batch)}권 · 남은 책 {len(todo) - len(batch)}권", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(Path(a[0]), Path(a[1]), Path(a[2]), *(int(x) for x in a[3:5]))
