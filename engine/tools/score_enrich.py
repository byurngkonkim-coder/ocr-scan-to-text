"""정답(truth.json)과 도구 출력(쪽별 page_NN.md)을 견줘 점수를 낸다.

사용: score.py <truth.json> <출력폴더> [<출력폴더> ...]
- 글자 재현율: 정답 글자(표 칸·도식 상자·본문) 가운데 출력에서 찾은 글자 비율
- 표 행 정확도: 정답 표의 한 행에 있는 칸들이 출력 표의 한 행에 칸으로 나뉘어 들어 있는 행의 비율
"""
import json
import sys
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path


def norm(s: str) -> str:
    return "".join(c for c in s if c.isalnum()).lower()


def coverage(gt: str, text: str) -> float:
    """정답 문자열 gt 가 text 안에 얼마나 들어 있는가(0~1). 둘 다 norm 된 값."""
    if not gt:
        return 1.0
    if gt in text:
        return 1.0
    if len(gt) <= 3:
        return 0.0
    m = SequenceMatcher(None, gt, text, autojunk=False)
    blk = m.find_longest_match(0, len(gt), 0, len(text))
    if blk.size == 0:
        return 0.0
    lo = max(0, blk.b - blk.a - len(gt) // 4)
    hi = min(len(text), lo + len(gt) + len(gt) // 2)
    win = text[lo:hi]
    got = sum(b.size for b in SequenceMatcher(None, gt, win, autojunk=False).get_matching_blocks() if b.size >= 2)
    return min(1.0, got / len(gt))


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(norm("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def out_rows(md: str) -> list[list[str]]:
    p = _Tables()
    p.feed(md)
    rows = list(p.rows)
    for line in md.splitlines():
        t = line.strip()
        if t.startswith("|") and t.endswith("|") and set(t) - set("|-: "):
            rows.append([norm(c) for c in t.strip("|").split("|")])
    return rows


def cell_ok(gt: str, cells: list[str]) -> bool:
    if len(gt) <= 3:
        # 각주 번호(수출자5)처럼 한 글자 더 붙은 칸은 같은 칸으로 본다
        return any(c.startswith(gt) and len(c) <= len(gt) + 1 for c in cells)
    return any(SequenceMatcher(None, gt, c, autojunk=False).ratio() >= 0.8 for c in cells)


def score(truth: dict, out_dir: Path) -> list[dict]:
    res = []
    for pg in truth["pages"]:
        f = out_dir / f"page_{pg['n']:02d}.md"
        md = f.read_text(encoding="utf-8") if f.exists() else ""
        text = norm(md)
        gts = [norm(x) for x in pg.get("labels", [])]
        gts += [norm(c) for t in pg.get("tables", []) for r in t for c in r if c]
        tot = sum(len(g) for g in gts)
        hit = sum(len(g) * coverage(g, text) for g in gts)
        rows = out_rows(md)
        r_tot = r_ok = 0
        for t in pg.get("tables", []):
            for r in t:
                cells = [norm(c) for c in r if c]
                if len(cells) < 2:
                    continue
                r_tot += 1
                r_ok += any(all(cell_ok(c, orow) for c in cells) for orow in rows)
        res.append({"id": pg["id"], "kind": pg["kind"], "chars": tot, "hit": hit,
                    "rows": r_tot, "rows_ok": r_ok, "img": "![" in md or "<img" in md,
                    "arrow": sum(md.count(a) for a in ("-->", "→", "->"))})
    return res


truth = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
allres = {Path(d).name: score(truth, Path(d)) for d in sys.argv[2:]}
names = list(allres)
print("쪽".ljust(10), "종류".ljust(14), *[f"{n}: 글자% 표행 그림 화살표".ljust(34) for n in names], sep=" | ")
for i, pg in enumerate(truth["pages"]):
    cols = []
    for n in names:
        r = allres[n][i]
        rows = f"{r['rows_ok']}/{r['rows']}" if r["rows"] else "-"
        cols.append(f"{100 * r['hit'] / r['chars']:5.1f}%  {rows:>6}  {'O' if r['img'] else 'X'}  {r['arrow']}".ljust(34))
    print(pg["id"].ljust(10), pg["kind"].ljust(14), *cols, sep=" | ")
for n in names:
    rs = allres[n]
    for label, sel in (("전체", lambda r: True), ("표 쪽", lambda r: "table" in r["kind"]), ("도식 쪽", lambda r: "diagram" in r["kind"])):
        s = [r for r in rs if sel(r)]
        ch, hit = sum(r["chars"] for r in s), sum(r["hit"] for r in s)
        rt, ro = sum(r["rows"] for r in s), sum(r["rows_ok"] for r in s)
        print(f"[{n}] {label}: 글자 재현율 {100 * hit / ch:.1f}% ({ch}자)" + (f", 표 행 정확도 {ro}/{rt} = {100 * ro / rt:.0f}%" if rt else ""))
