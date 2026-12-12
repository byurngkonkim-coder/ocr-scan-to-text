"""표·도식 보강 회귀 점검 — 정답 세트 16쪽을 지금 지시문·모델로 다시 돌려 합격선과 견준다.

Gemini 를 실제로 부른다(쪽 16장 전송, 요금 발생) — 지시문·모델·응답 검사를 고쳤을 때만 손으로 돌린다.
합격선(intent 2026-12-12 2절): 도식 쪽 글자 98% · 표 행 95% · 화살표 연결 90% 이상.

사용(engine 폴더에서): venv/Scripts/python.exe -X utf8 tools/enrich_golden.py
정답 세트(tests/data/figure_enrich/ — 쪽 그림·정답·읽은 글자)는 책 저작물이라 git 에 올리지 않는다(이 PC 에만 있다).
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))

from core import figure_enrich  # noqa: E402

DATA = ENGINE / "tests" / "data" / "figure_enrich"
OUT = ENGINE / "tests" / "output" / "figure_enrich"


def main() -> int:
    truth = json.loads((DATA / "truth.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    t0, bad = time.time(), 0
    for pg in truth["pages"]:
        name = f"page_{pg['n']:02d}.md"
        hints = (DATA / "hints" / name).read_text(encoding="utf-8")
        text, why = figure_enrich.ask(Image.open(DATA / "pages" / f"{pg['id']}.png"), hints)
        bad += text is None
        print(f"{name} {pg['id']:10} {'합격' if text else '불합격 — ' + why}", flush=True)
        (OUT / name).write_text(text or hints, encoding="utf-8")     # 불합격 쪽은 실제 동작처럼 옛 글 그대로
    print(f"16쪽 {time.time() - t0:.0f}초, 응답 불합격 {bad}쪽")
    for tool in ("score_enrich.py", "score_enrich_edges.py"):
        subprocess.run([sys.executable, "-X", "utf8", str(ENGINE / "tools" / tool), str(DATA / "truth.json"), str(OUT)],
                       check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
