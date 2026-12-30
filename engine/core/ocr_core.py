"""3개 OCR 프로그램 공용 고성능 RapidOCR 코어.

01_OCR_스캔파일텍스트추출프로그램, MyOCR, 파일형식변환기_MD 가 동일한 파일을 공유한다.
(USB 이식·독립 실행을 위해 각 저장소에 같은 사본을 두고 해시 일치 테스트로 드리프트를 막는다.)

핵심 최적화 (실물 2000x3557 스캔 PDF 4쪽 밀집 본문 실측, 2026-12-30):
  - Global.max_side_len=4000 : 원본 해상도 글자 크롭 유지 (기존 2000 강제 축소 제거)
  - Det.limit_type='max', Det.limit_side_len=1600 : 검출 단계만 1600 상한으로 고속화
  - enable_cpu_mem_arena=True, inter_op=1, intra_op=동적 최적화, rec_batch_num=16/24
  - 스레드별 전용 RapidOCR 세션 : 다중 스레드 경합 및 update_params 레이스 제거
  - PDF 단일 이미지 무재샘플 추출 : PyMuPDF extract_image 직결 (30~40ms/쪽)
  - 저신뢰 줄 정밀 재인식 : 신뢰도 0.85 미만 줄만 여유 패딩 + 휘도 정규화 후 배치 재인식
"""
from __future__ import annotations

import os
import threading
from typing import Any

import numpy as np

DEFAULT_MAX_SIDE_LEN = 4000
DEFAULT_DET_LIMIT_SIDE = 1600
DEFAULT_REC_BATCH_NUM = 16
LOW_CONF_RESCUE_THRESH = 0.85
LOW_CONF_RESCUE_GAIN = 0.02
LOW_CONF_RESCUE_MAX_LINES = 8
_MIN_RESCUE_SCORE = 0.35

_TLS = threading.local()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def optimal_intra_threads(workers: int = 1) -> int:
    """동시 작업자 수와 CPU 코어 수에 맞춘 ONNX intra_op 스레드 수."""
    override = _env_int("OCR_INTRA_THREADS", 0)
    if override > 0:
        return override
    cpus = os.cpu_count() or 4
    if workers <= 1:
        return min(6, max(2, cpus // 3))
    return max(2, min(4, cpus // max(workers, 1)))


def optimal_page_workers(page_count: int, max_workers: int = 4) -> int:
    """다중 페이지 PDF 병렬 OCR 작업자 수."""
    if page_count <= 1:
        return 1
    override = _env_int("OCR_PAGE_WORKERS", 0)
    if override > 0:
        return max(1, min(override, page_count))
    cpus = os.cpu_count() or 4
    return max(1, min(max_workers, page_count, cpus // 4))


def normalize_lang(lang: str) -> str:
    """세 프로그램의 언어 표기(kor+eng/korean/eng/en/japan/ch)를 통일 키로 정규화."""
    low = (lang or "").strip().lower()
    if any(k in low for k in ("kor", "korean", "ko")):
        return "korean"
    if low in ("en", "eng", "english"):
        return "en"
    if low in ("japan", "jpn", "ja"):
        return "japan"
    if low in ("ch", "chi", "zh", "chinese"):
        return "ch"
    return low or "korean"


def build_rapidocr_params(
    lang: str = "kor+eng",
    *,
    threads: int | None = None,
    workers: int = 1,
    max_side_len: int | None = None,
    det_limit_side: int | None = None,
    rec_batch_num: int | None = None,
    log_level: str = "error",
) -> dict[str, Any]:
    """해상도 분리 + ORT 튜닝이 적용된 RapidOCR 파라미터 생성."""
    from rapidocr.utils.typings import LangRec, ModelType, OCRVersion

    intra = threads if (threads is not None and threads > 0) else optimal_intra_threads(workers)
    if rec_batch_num is not None and rec_batch_num > 0:
        batch = rec_batch_num
    else:
        env_batch = _env_int("OCR_REC_BATCH_NUM", 0)
        batch = env_batch if env_batch > 0 else (24 if workers <= 1 else DEFAULT_REC_BATCH_NUM)

    # 방향 판별(cls) 끔 — 짧은 줄을 뒤집힌 글자로 보고 180° 돌려 읽어 줄이 깨지거나 빠졌다(2026-10-13)
    params: dict[str, Any] = {
        "Global.use_cls": False,
        "Global.log_level": log_level,
        "Global.max_side_len": max_side_len or _env_int("OCR_MAX_SIDE_LEN", DEFAULT_MAX_SIDE_LEN),
        "Det.limit_type": "max",
        "Det.limit_side_len": det_limit_side or _env_int("OCR_DET_LIMIT_SIDE", DEFAULT_DET_LIMIT_SIDE),
        "EngineConfig.onnxruntime.enable_cpu_mem_arena": True,
        "EngineConfig.onnxruntime.intra_op_num_threads": intra,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Rec.rec_batch_num": batch,
    }

    norm = normalize_lang(lang)
    rec = {
        "korean": (OCRVersion.PPOCRV5, LangRec.KOREAN),
        "en": (OCRVersion.PPOCRV5, LangRec.EN),
        "japan": (OCRVersion.PPOCRV4, LangRec.JAPAN),
    }.get(norm)
    if rec is not None:
        params.update({
            "Rec.ocr_version": rec[0],
            "Rec.lang_type": rec[1],
            "Rec.model_type": ModelType.MOBILE,
        })
    return params


def create_rapidocr(
    lang: str = "kor+eng",
    *,
    threads: int | None = None,
    workers: int = 1,
    **kw: Any,
):
    """호출 시점에 rapidocr.RapidOCR 을 참조해 새 인스턴스를 만든다."""
    import rapidocr

    params = build_rapidocr_params(lang, threads=threads, workers=workers, **kw)
    return rapidocr.RapidOCR(params=params)


def _thread_cache() -> dict[tuple, Any]:
    cache = getattr(_TLS, "engines", None)
    if cache is None:
        cache = {}
        _TLS.engines = cache
    return cache


def clear_thread_cache() -> None:
    """현재 스레드의 RapidOCR 세션 캐시를 비운다."""
    _thread_cache().clear()


def get_thread_engine(
    lang: str = "kor+eng",
    *,
    threads: int | None = None,
    workers: int = 1,
    force_new: bool = False,
):
    """현재 스레드 전용 RapidOCR 세션을 반환한다.

    rapidocr.RapidOCR 함수/클래스 객체 id 를 키에 포함하므로 테스트에서 monkeypatch 시
    캐시가 이전 가짜·실제 객체를 재사용하지 않는다.
    """
    import rapidocr

    norm = normalize_lang(lang)
    intra = threads if (threads is not None and threads > 0) else optimal_intra_threads(workers)
    key = (id(rapidocr.RapidOCR), norm, intra, workers <= 1)
    cache = _thread_cache()
    if not force_new and key in cache:
        return cache[key]
    engine = create_rapidocr(lang, threads=intra, workers=workers)
    cache[key] = engine
    return engine


def prepare_ocr_rgb(
    rgb: np.ndarray,
    min_short_side: int = 960,
    max_long_side: int = 3600,
) -> tuple[np.ndarray, float]:
    """저해상도 RGB 이미지만 부드럽게 Lanczos 확대한다. 고해상도는 그대로 통과."""
    if rgb is None or rgb.ndim < 2:
        return rgb, 1.0
    h, w = rgb.shape[:2]
    short_side = min(h, w)
    long_side = max(h, w)
    if short_side < 64 or short_side >= 700 or long_side >= 1000:
        return rgb, 1.0
    import cv2

    scale = min(min_short_side / short_side, max_long_side / long_side, 2.0)
    if scale <= 1.05:
        return rgb, 1.0
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    return cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LANCZOS4), float(nw) / float(w)


def scale_boxes(boxes: Any, inv_scale: float):
    """prepare_ocr_rgb 로 확대한 좌표를 원본 좌표계로 되돌린다."""
    if boxes is None or abs(inv_scale - 1.0) < 1e-6:
        return boxes
    arr = np.asarray(boxes, dtype=np.float32) * float(inv_scale)
    return arr


def _normalize_crop_luma(crop: np.ndarray) -> np.ndarray:
    """작은 저신뢰 줄 크롭의 휘도(Y)만 부드럽게 정규화한다(이진화·색 채널 손상 금지)."""
    import cv2

    h, w = crop.shape[:2]
    if h < 36:
        scale = min(2.0, 48.0 / max(1, h))
        crop = cv2.resize(crop, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                          interpolation=cv2.INTER_CUBIC)
    ycrcb = cv2.cvtColor(crop, cv2.COLOR_RGB2YCrCb)
    y = ycrcb[:, :, 0].astype(np.float32)
    # 어두운 배경/반전 텍스트 쪽은 건드리지 않는다
    if float(np.median(y)) < 120.0:
        return crop
    lo = float(np.percentile(y, 1.0))
    hi = float(np.percentile(y, 99.0))
    if hi - lo < 40.0:
        return crop
    y_norm = (y - lo) * ((248.0 - 25.0) / (hi - lo)) + 25.0
    ycrcb[:, :, 0] = np.clip(y_norm, 0.0, 255.0).astype(np.uint8)
    return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2RGB)


def _crop_line(rgb: np.ndarray, box: Any) -> np.ndarray | None:
    """줄 바운딩 박스를 여유 패딩으로 크롭한다."""
    H, W = rgb.shape[:2]
    pts = np.asarray(box, dtype=np.float32)
    if pts.ndim == 1 and pts.size >= 4:
        x0, y0, x1, y1 = float(pts[0]), float(pts[1]), float(pts[2]), float(pts[3])
    elif pts.ndim == 2 and pts.shape[1] >= 2:
        x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
        x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
    else:
        return None
    bh = max(1.0, y1 - y0)
    pad_y = max(4, int(round(0.18 * bh)))
    pad_x = max(8, int(round(0.25 * bh)))
    cx0, cy0 = max(0, int(np.floor(x0)) - pad_x), max(0, int(np.floor(y0)) - pad_y)
    cx1, cy1 = min(W, int(np.ceil(x1)) + pad_x), min(H, int(np.ceil(y1)) + pad_y)
    if cx1 - cx0 < 10 or cy1 - cy0 < 8:
        return None
    return np.ascontiguousarray(rgb[cy0:cy1, cx0:cx1])


def _recognize_crops(engine: Any, crops: list[np.ndarray]) -> list[tuple[str, float]]:
    """엔진 설정을 오염시키지 않고 잘라 낸 줄 크롭들을 인식한다."""
    if not crops:
        return []
    text_rec = getattr(engine, "text_rec", None)
    if text_rec is not None:
        try:
            from rapidocr.ch_ppocr_rec.typings import TextRecInput

            rec_out = text_rec(TextRecInput(img=crops, return_word_box=False))
            txts = list(getattr(rec_out, "txts", None) or ())
            scores = list(getattr(rec_out, "scores", None) or ())
            return [
                (str(t).strip(), float(s))
                for t, s in zip(txts, scores)
            ]
        except Exception:
            pass

    # text_rec 이 없는 대역 객체·구형 인터페이스 폴백 (설정 복원 보장)
    saved = {k: getattr(engine, k) for k in ("use_det", "use_cls", "use_rec") if hasattr(engine, k)}
    out: list[tuple[str, float]] = []
    try:
        for crop in crops:
            res = engine(crop, use_det=False, use_cls=False, use_rec=True)
            txts = list(getattr(res, "txts", None) or ())
            scores = list(getattr(res, "scores", None) or ())
            if txts and scores:
                out.append((str(txts[0]).strip(), float(scores[0])))
            else:
                out.append(("", 0.0))
    finally:
        for k, v in saved.items():
            try:
                setattr(engine, k, v)
            except Exception:
                pass
    return out


def rescue_low_conf_lines(
    engine: Any,
    rgb: np.ndarray,
    txts: list[str],
    scores: list[float],
    boxes: Any,
    *,
    threshold: float = LOW_CONF_RESCUE_THRESH,
    min_gain: float = LOW_CONF_RESCUE_GAIN,
    max_lines: int = LOW_CONF_RESCUE_MAX_LINES,
) -> tuple[list[str], list[float], int]:
    """신뢰도가 낮은 줄만 원본에서 여유 크롭 + 휘도 정규화 후 재인식해 구제한다."""
    if not txts or not scores or boxes is None or rgb is None or rgb.ndim != 3:
        return list(txts), list(scores), 0
    if len(txts) != len(scores) or len(txts) != len(boxes):
        return list(txts), list(scores), 0

    candidates = [
        (float(scores[i]), i)
        for i in range(len(txts))
        if _MIN_RESCUE_SCORE <= float(scores[i]) < threshold and str(txts[i]).strip()
    ]
    if not candidates:
        return list(txts), list(scores), 0

    candidates.sort(key=lambda item: item[0])
    selected: list[tuple[int, np.ndarray]] = []
    for _sc, idx in candidates[:max_lines]:
        crop = _crop_line(rgb, boxes[idx])
        if crop is not None:
            selected.append((idx, _normalize_crop_luma(crop)))
    if not selected:
        return list(txts), list(scores), 0

    try:
        recognized = _recognize_crops(engine, [c for _i, c in selected])
    except Exception:
        return list(txts), list(scores), 0

    out_txts = list(txts)
    out_scores = [float(s) for s in scores]
    rescued = 0
    for (idx, _crop), (new_txt, new_score) in zip(selected, recognized):
        old_txt = str(txts[idx]).strip()
        old_score = float(scores[idx])
        if not new_txt or new_score < old_score + min_gain:
            continue
        ratio = len(new_txt) / max(1, len(old_txt))
        if not (0.5 <= ratio <= 2.2):
            continue
        out_txts[idx] = new_txt
        out_scores[idx] = float(new_score)
        rescued += 1
    return out_txts, out_scores, rescued


def _decode_embedded_rgb(raw_bytes: bytes, rotation: int) -> np.ndarray | None:
    import cv2

    buf = np.frombuffer(raw_bytes, dtype=np.uint8)
    if buf.size == 0:
        return None
    img = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        rgb = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    elif img.ndim == 3 and img.shape[2] == 4:
        rgb = cv2.cvtColor(img, cv2.COLOR_BGRA2RGB)
    elif img.ndim == 3 and img.shape[2] == 3:
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    else:
        return None
    rot = rotation % 360
    if rot == 90:
        rgb = cv2.rotate(rgb, cv2.ROTATE_90_CLOCKWISE)
    elif rot == 180:
        rgb = cv2.rotate(rgb, cv2.ROTATE_180)
    elif rot == 270:
        rgb = cv2.rotate(rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
    h, w = rgb.shape[:2]
    if w < 64 or h < 64:
        return None
    return np.ascontiguousarray(rgb)


def extract_pdf_page_rgb(doc: Any, page_index: int, dpi: int = 200) -> np.ndarray:
    """스캔 PDF 쪽을 RGB numpy 배열로 추출한다.

    단일 전면 이미지 쪽(텍스트 오버레이·SMask 없음)은 리샘플링 없이 원본 JPEG/PNG 바이트를
    직접 디코딩(약 30~40ms/쪽). 조건에 맞지 않으면 PyMuPDF pixmap 렌더링으로 폴백.
    """
    import pymupdf

    page = doc.load_page(page_index)
    try:
        if not page.get_text("text").strip():
            imgs = page.get_images(full=True)
            if len(imgs) == 1:
                xref = imgs[0][0]
                smask = imgs[0][1]
                cs_name = str(imgs[0][5] or "").lower()
                if not smask and "cmyk" not in cs_name:
                    rects = page.get_image_rects(xref)
                    page_area = max(1.0, float(page.rect.width * page.rect.height))
                    if rects and float(rects[0].width * rects[0].height) >= 0.85 * page_area:
                        info = doc.extract_image(xref)
                        raw = info.get("image") if info else None
                        if raw:
                            decoded = _decode_embedded_rgb(raw, int(getattr(page, "rotation", 0) or 0))
                            if decoded is not None:
                                return decoded
    except Exception:
        pass

    zoom = float(dpi) / 72.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    return np.ascontiguousarray(arr)


def extract_pdf_page_pil(doc: Any, page_index: int, dpi: int = 200):
    """스캔 PDF 쪽을 PIL RGB 이미지로 추출한다."""
    from PIL import Image

    return Image.fromarray(extract_pdf_page_rgb(doc, page_index, dpi=dpi), mode="RGB")
