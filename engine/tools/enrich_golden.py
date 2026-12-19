"""표·도식 보강 회귀 점검 — 정답 세트 16쪽을 지금 지시문·모델로 다시 돌려 합격선과 견준다.

Antigravity 로 실제로 보낸다(쪽 16장, 구독 한도 사용) — 지시문·모델·응답 검사를 고쳤을 때만 손으로 돌린다.
합격선(intent 2026-12-12 2절): 도식 쪽 글자 98% · 표 행 95% · 화살표 연결 90% 이상.

사용(engine 폴더에서): venv/Scripts/python.exe -X utf8 tools/enrich_golden.py [--model auto]
정답 세트(tests/data/figure_enrich/ — 쪽 그림·정답·읽은 글자)는 책 저작물이라 git 에 올리지 않는다(이 PC 에만 있다).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))

from core import figure_enrich as fe  # noqa: E402
from tools import agy_enrich  # noqa: E402

DATA = ENGINE / "tests" / "data" / "figure_enrich"
OUT = ENGINE / "tests" / "output" / "figure_enrich"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="auto")
    ap.add_argument("--size", type=int, default=agy_enrich.SIZE)
    a = ap.parse_args()
    truth = json.loads((DATA / "truth.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    img_dir = agy_enrich.IMG_ROOT / "golden"      # 프로젝트 폴더 안의 그림은 에이전트가 열다 멈춘다
    img_dir.mkdir(parents=True, exist_ok=True)
    imgs, hints = {}, {}
    for pg in truth["pages"]:
        n = pg["n"]
        imgs[n] = Path(shutil.copy(DATA / "pages" / f"{pg['id']}.png", img_dir / f"{n:02d}.png"))
        hints[n] = (DATA / "hints" / f"page_{n:02d}.md").read_text(encoding="utf-8")
    t0, got = time.time(), {}
    first, second = (agy_enrich.LOW, agy_enrich.HIGH) if a.model == "auto" else (a.model, a.model)

    def ask(nos: list[int], model: str) -> None:
        for part in agy_enrich.bundles(nos, a.size):
            with tempfile.TemporaryDirectory() as d:
                q = Path(d) / "q.md"
                q.write_text(agy_enrich.prompt(imgs, part, hints), encoding="utf-8")
                new = agy_enrich.split_answer(agy_enrich.ask_agy(q, model), part)
            got.update({n: t for n, t in new.items() if not fe.check(t, hints[n])})
            print(f"{model}: {len(part)}쪽 보냄 · {len(new)}쪽 받음", flush=True)

    ask(list(imgs), first)
    if a.model == "auto":
        ask([n for n, t in sorted(got.items()) if "[도식]" in t], second)
    for n in imgs:                                # 불합격 쪽은 실제 동작처럼 옛 글 그대로
        (OUT / f"page_{n:02d}.md").write_text(got.get(n, hints[n]), encoding="utf-8")
    print(f"{len(imgs)}쪽 {time.time() - t0:.0f}초, 응답 불합격 {len(imgs) - len(got)}쪽")
    for tool in ("score_enrich.py", "score_enrich_edges.py"):
        subprocess.run([sys.executable, "-X", "utf8", str(ENGINE / "tools" / tool), str(DATA / "truth.json"), str(OUT)],
                       check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
