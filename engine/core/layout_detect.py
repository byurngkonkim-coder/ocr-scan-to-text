"""쪽 그림에서 표·도식 상자를 찾는다(이 PC 안에서, 무료) — 배치 감지 모델 PP-DocLayoutV2(MinerU 와 함께 설치됨).

쓰는 곳 두 군데(2026-12-20 사용자 요청 '식별자로 남기고 그 자리만 정확하게 대체, 낭비 금지'):
  1. OCR 때 표·도식 자리에 빈 식별자를 남긴다(ocr_gradio._process_page → object_place 가 채운다)
  2. 보강 전에 표·도식이 있는 쪽만 골라 보낸다(tools/agy_enrich → figure_enrich.pages_to_send)
모델이 없는 PC 에서는 아무 일도 하지 않고 예전 방식(글로 짐작)으로 돌아간다.
"""
from __future__ import annotations

import functools
import json
import threading
from pathlib import Path

import numpy as np

from core import config

_LABELS = ("abstract algorithm aside_text chart content display_formula doc_title figure_title footer footer_image "
           "footnote formula_number header header_image image inline_formula number paragraph_title reference "
           "reference_content seal table text vertical_text vision_footnote").split()
_SCORE_MIN = .4
_OVERLAP = .3           # 이만큼 겹친 상자는 한 표·도식
_FIG_LINES = 4          # 그림·차트는 안에 글자 줄이 이만큼 있어야 도식이다(사진·장식 제외)
_COVER = .8             # 쪽을 이만큼 덮는 그림은 장 표지다
_SAVE_EVERY = 20
_lock = threading.Lock()


def _model() -> Path:
    return Path(config.get("layout_model") or "").expanduser()


def available() -> bool:
    return _model().is_file()


@functools.lru_cache(maxsize=1)
def _session(path: str):
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.intra_op_num_threads = 4          # 일괄 OCR 과 함께 돌 때 CPU 를 다 쓰지 않게
    return ort.InferenceSession(path, o, providers=["CPUExecutionProvider"])


def boxes(image) -> list[tuple[str, list[float]]]:
    """→ [(table·chart·image, 쪽 크기 대비 [x1, y1, x2, y2])]"""
    w, h = image.size
    a = np.asarray(image.convert("RGB").resize((800, 800), 3), np.float32).transpose(2, 0, 1)[None] / 255
    with _lock:
        ses = _session(str(_model()))
    rows = ses.run(None, {"im_shape": np.array([[800, 800]], np.float32), "image": a,
                          "scale_factor": np.array([[800 / h, 800 / w]], np.float32)})[0]
    return [(_LABELS[int(r[0])], [float(v) / d for v, d in zip(r[2:6], (w, h, w, h))])
            for r in rows if r[1] >= _SCORE_MIN and _LABELS[int(r[0])] in ("table", "chart", "image")]


def _inside(a, b) -> float:
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))


def merge(found: list[tuple[str, list[float]]]) -> list[tuple[str, list[float]]]:
    """겹친 상자를 합쳐 위에서 아래로. 표끼리 합치면 표, 그림이 섞이면 mixed(표가 든 도식)."""
    out: list[tuple[str, list[float]]] = []
    for kind, box in found:
        while hit := next((o for o in out if max(_inside(o[1], box), _inside(box, o[1])) > _OVERLAP), None):
            out.remove(hit)
            kinds = {kind, hit[0]}
            kind = kinds.pop() if len(kinds) == 1 else "mixed" if kinds & {"table", "mixed"} else "image"
            box = [*map(min, box[:2], hit[1][:2]), *map(max, box[2:], hit[1][2:])]
        out.append((kind, box))
    return sorted(out, key=lambda o: (o[1][1], o[1][0]))


def _text_lines(image, box) -> int:
    """상자 안에서 읽히는 글자 줄 수"""
    from core import rapidocr_engine
    w, h = image.size
    crop = image.convert("RGB").crop((int(box[0] * w), int(box[1] * h), int(box[2] * w) + 1, int(box[3] * h) + 1))
    r = rapidocr_engine.get_engine(lang="kor+eng")(np.asarray(crop))
    return sum(s >= .6 and sum(c.isalnum() for c in t) >= 2 for t, s in zip(r.txts or [], r.scores or []))


def objects(image, full=None) -> list[dict]:
    """쪽 그림 → 표·도식 [{kind: 표|도식, box}], 위에서 아래로. full: 글자 줄을 셀 큰 그림을 주는 함수(없으면 image)."""
    out, big = [], None
    for kind, box in merge(boxes(image)):
        if kind in ("chart", "image"):
            if (box[2] - box[0]) * (box[3] - box[1]) > _COVER:
                continue
            big = big or (full() if full else image)
            if _text_lines(big, box) < _FIG_LINES:
                continue
        out.append({"kind": "표" if kind == "table" else "도식", "box": [round(v, 4) for v in box]})
    return out


# ── 책 한 권 감지 — 결과를 보관해 다시 보지 않는다 ───────────────────────────

def path_of(md_path: Path) -> Path:
    from core import figure_enrich
    return figure_enrich.cache_path(md_path).parent / "_감지" / f"{Path(md_path).stem}.json"


def known(md_path: Path) -> dict[int, list] | None:
    """끝까지 감지한 책의 {쪽: 표·도식}. 감지한 적이 없거나 도중이면 None."""
    from core import figure_enrich
    d = figure_enrich._read_json(path_of(md_path))
    return {int(n): v for n, v in d["pages"].items()} if d.get("done") else None


def scan(md_path: Path, pdf: Path, at: dict[int, int], gate=lambda: None) -> None:
    """at: {OCR 때 쪽: 지금 PDF 쪽}. 멈췄다 이어 하면 남은 쪽만 본다. gate 는 쪽마다 부르는 멈춤 확인."""
    from core import figure_enrich, pdf_splitter
    p = path_of(md_path)
    d = figure_enrich._read_json(p) or {"done": False, "pages": {}}
    if d["done"]:
        return
    p.parent.mkdir(parents=True, exist_ok=True)

    def save():
        figure_enrich._replace(p, json.dumps(d, ensure_ascii=False))
    left = [n for n in sorted(at) if str(n) not in d["pages"]]
    for i, n in enumerate(left, 1):
        gate()
        small = next(iter(pdf_splitter.iter_pdf_pages(pdf, dpi=100, first_page=at[n], last_page=at[n])))
        d["pages"][str(n)] = objects(small, lambda: figure_enrich._render(pdf, at[n]))
        if i % _SAVE_EVERY == 0:
            save()
    d["done"] = True
    save()
