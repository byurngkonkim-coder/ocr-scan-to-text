"""Gemini [연결] 목록을 정답 edges 와 견준다. 사용: score_edges.py <truth.json> <out_gemini>"""
import json
import sys
from difflib import SequenceMatcher
from pathlib import Path


def norm(s: str) -> str:
    return "".join(c for c in s if c.isalnum()).lower()


def same(gt: str, pred: str) -> bool:
    if not gt or not pred:
        return False
    if gt == pred or (len(gt) >= 4 and gt in pred):
        return True
    return SequenceMatcher(None, gt, pred, autojunk=False).ratio() >= 0.75


truth = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
d = Path(sys.argv[2])
T = dict(gt=0, ok=0, rev=0, miss=0, pred=0, pred_ok=0, unsure=0)
for pg in truth["pages"]:
    if not pg.get("edges"):
        continue
    f = d / f"page_{pg['n']:02d}.md"
    preds = []
    for line in (f.read_text(encoding="utf-8").splitlines() if f.exists() else []):
        if " -> " not in line or line.startswith(">"):
            continue
        a, _, rest = line.partition(" -> ")
        b = rest.split(" : ")[0].replace("(?)", "")
        T["unsure"] += "(?)" in line
        preds.append((norm(a), norm(b)))
    gts = [(norm(a), norm(b)) for a, b in pg["edges"]]
    ok = rev = 0
    for a, b in gts:
        if any(same(a, x) and same(b, y) for x, y in preds):
            ok += 1
        elif any(same(b, x) and same(a, y) for x, y in preds):
            rev += 1
    pred_ok = sum(any(same(a, x) and same(b, y) for a, b in gts) for x, y in preds)
    print(f"{pg['id']:10} 정답 {len(gts):2}개 | 맞음 {ok:2} | 방향 반대 {rev} | 빠짐 {len(gts) - ok - rev} | Gemini 가 낸 연결 {len(preds):2}개 중 정답과 일치 {pred_ok}")
    T["gt"] += len(gts); T["ok"] += ok; T["rev"] += rev; T["miss"] += len(gts) - ok - rev
    T["pred"] += len(preds); T["pred_ok"] += pred_ok
print(f"합계: 정답 {T['gt']}개 중 맞음 {T['ok']} ({100 * T['ok'] / T['gt']:.0f}%), 방향 반대 {T['rev']}, 빠짐 {T['miss']} | "
      f"Gemini 연결 {T['pred']}개 중 정답 일치 {T['pred_ok']} ({100 * T['pred_ok'] / max(1, T['pred']):.0f}%), 불확실 표시 {T['unsure']}")
