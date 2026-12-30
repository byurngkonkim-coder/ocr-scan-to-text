"""RapidOCR (ONNX Runtime) 엔진 — 이 도구의 유일한 로컬 OCR (한글 v5 모델).

별도 프로그램 설치 없이 순수 Python 및 ONNX Runtime만으로 CPU에서 고속·고정확도 텍스트 인식을 수행합니다.
본문 판독(smart_run)·그림 감지·빈 쪽 판정(read_boxes)이 모두 이 엔진을 쓴다.
공용 설정·세션·저신뢰 줄 재인식은 core.ocr_core, 레이아웃 기하는 core.page_layout 에 있다.
"""
from __future__ import annotations

import logging
import re
import threading

import numpy as np
from PIL import Image

from core import config, hanja_reader, ocr_core, page_heads, side_blocks
from core.char_normalizer import has_jamo_decomposition
from core.page_layout import (  # noqa: F401 — 기존 테스트·호출부 하위 호환 re-export
    INDENT_MIN,
    MARGIN_TOL,
    _NOT_FOOTER_RE,
    _PROSE_LINE_CHARS,
    _SENT_END_LINE,
    _SIDE_BODY_BELOW,
    _SIDE_MAX_LINES,
    _drop_page_footer,
    _geometry,
    _insert_anchors,
    _join_sentence_wraps,
    _lift_side_headings,
    _looks_like_page_footer,
    _mark_paragraph_starts,
    _order_columns,
    _order_two_columns,
)
from core.types import OCREngine, OCRResult

logger = logging.getLogger(__name__)

# 지연 로드 참조(하위 호환용 — 실제 세션은 ocr_core 가 스레드별로 보관)
_ENGINE_INSTANCE = None
_ENGINE_LANG = None
_RETRY_LOCK = threading.Lock()   # 판독 실패 쪽 재시도는 한 번에 하나씩
_HANJA_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def is_available() -> bool:
    """RapidOCR 및 ONNX Runtime 사용 가능 여부 확인."""
    try:
        import rapidocr  # noqa: F401
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def engine_params(lang: str = "kor+eng") -> dict:
    """RapidOCR 설정 — 본문 판독과 표 칸 판독(core.table_structure)이 함께 쓴다."""
    return ocr_core.build_rapidocr_params(lang, workers=config.get_parallel_workers())


def get_engine(lang: str = "kor+eng"):
    """스레드 전용으로 지연 초기화된 RapidOCR 엔진 인스턴스 반환."""
    global _ENGINE_INSTANCE, _ENGINE_LANG

    workers = config.get_parallel_workers()
    force_new = _ENGINE_INSTANCE is None or _ENGINE_LANG != lang
    try:
        engine = ocr_core.get_thread_engine(lang, workers=workers, force_new=force_new)
        _ENGINE_INSTANCE = engine
        _ENGINE_LANG = lang
        return engine
    except Exception as e:
        logger.warning(f"RapidOCR Korean 모델 초기화 실패, 기본 모델로 전환: {e}")
        from rapidocr import RapidOCR

        engine = RapidOCR()
        _ENGINE_INSTANCE = engine
        _ENGINE_LANG = lang
        return engine


def _read(engine, rgb_array: np.ndarray):
    """한글 엔진 호출 — 언제나 같은 인자로 부른다.

    RapidOCR 은 호출 인자(text_score·return_word_box 등)를 엔진 설정에 남긴다. 스레드별 세션을 쓰지만
    호출 계약을 고정해 점수 문턱은 받은 뒤 직접 건다.
    """
    return engine(
        rgb_array,
        use_det=True,
        use_cls=False,
        use_rec=True,
        return_word_box=True,
        return_single_char_box=True,
        text_score=0.0,
    )


def read_boxes(image: Image.Image, lang: str = "kor+eng") -> list[tuple[str, float, tuple[int, int, int, int]]]:
    """이미지의 글자 줄마다 (글자, 신뢰도 0~1, 상자 x·y·w·h) — 그림·표 감지에서 쓴다."""
    result = _read(get_engine(lang=lang), np.array(image.convert("RGB")))
    if result is None or getattr(result, "txts", None) is None or getattr(result, "boxes", None) is None:
        return []
    out = []
    for text, score, box in zip(result.txts, result.scores, result.boxes):
        if float(score) < hanja_reader.TEXT_SCORE:
            continue
        pts = np.asarray(box)
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        out.append((str(text).strip(), float(score), (int(x0), int(y0), int(x1 - x0), int(y1 - y0))))
    return out


def _rescue_non_hanja(engine, rgb: np.ndarray, lines: list[str], boxes: list, scores: list[float]) -> None:
    """한자 복원이 개입하지 않은 저신뢰 줄만 원본 크롭 + 휘도 정규화로 정밀 재인식한다."""
    if not lines or len(lines) != len(boxes) or len(lines) != len(scores):
        return
    idxs = [
        i for i, (t, s) in enumerate(zip(lines, scores))
        if 0.35 <= float(s) < ocr_core.LOW_CONF_RESCUE_THRESH and t.strip() and not _HANJA_RE.search(t)
    ]
    if not idxs:
        return
    sub_t = [lines[i] for i in idxs]
    sub_s = [scores[i] for i in idxs]
    sub_b = [boxes[i] for i in idxs]
    new_t, new_s, rescued = ocr_core.rescue_low_conf_lines(engine, rgb, sub_t, sub_s, sub_b)
    if rescued:
        for k, i in enumerate(idxs):
            lines[i] = new_t[k]
            scores[i] = new_s[k]


def run(image: Image.Image, lang: str = "kor+eng", fast: bool = False, refine: bool = True,
        anchors: list[tuple[float, str]] | None = None, lift_blocks: bool = False) -> OCRResult:
    """
    이미지에 RapidOCR(ONNX)을 실행하고 OCRResult 반환.

    Args:
        image: PIL 이미지
        lang: 언어 코드 (kor+eng, kor, eng 등)
        fast: True 면 저신뢰 줄 정밀 재인식을 건너뛴다
        refine: 한국어 띄어쓰기, 맞춤법 및 OCR 노이즈 정제 규칙 자동 적용 여부

    Returns:
        OCRResult (text, confidence, engine, has_jamo_split)
    """
    engine = get_engine(lang=lang)
    image_rgb = image if image.mode == "RGB" else image.convert("RGB")
    rgb_array = np.array(image_rgb)
    # 저해상도 이미지만 부드럽게 Lanczos 확대 (고해상도 스캔은 무비용 통과)
    proc_rgb, _scale = ocr_core.prepare_ocr_rgb(rgb_array)

    result = _read(engine, proc_rgb)

    if result is None or getattr(result, "txts", None) is None or not result.txts:
        return OCRResult(
            text="\n\n".join(t for _f, t in sorted(anchors or [])),   # 표만 있는 쪽
            confidence=100.0,
            engine=OCREngine.RAPIDOCR,
            has_jamo_split=False,
        )

    # 한국어 모델이면 한자 자리를 중국어 모델로 다시 읽어 끼운다(core.hanja_reader). 끄면 한글만.
    korean = any(k in lang.lower() for k in ("kor", "korean", "ko"))
    if korean and config.get_hanja_reading():
        lines, line_boxes, line_scores = hanja_reader.fill(proc_rgb, result)
    else:
        lines, line_boxes, line_scores = [], [], []
        for text, score, box in zip(result.txts, result.scores, result.boxes):
            if float(score) >= hanja_reader.TEXT_SCORE and str(text).strip():
                lines.append(str(text).strip())
                line_boxes.append(box)
                line_scores.append(float(score))

    if not fast and lines:
        _rescue_non_hanja(engine, proc_rgb, lines, line_boxes, line_scores)

    # 0.0~1.0 score -> 0.0~100.0 스케일. 한자로 되살린 한문 줄(점수 0)은 쪽 신뢰도에 넣지 않는다
    confs = [s * 100.0 for s in line_scores if s > 0]

    blocks: list = []
    heads = None
    if len(line_boxes) == len(lines):
        ordered, ordered_boxes = _order_columns(lines, line_boxes)
        # 여러 단 쪽에서는 오른쪽 단의 짧은 줄이 '본문 밖 좁은 줄'로 보여 방주로 오인된다 → 1단 쪽만
        one_column = ordered == lines
        if one_column:
            ordered, ordered_boxes = _lift_side_headings(lines, line_boxes)
        lines, line_boxes = _drop_page_footer(ordered, ordered_boxes)
        if one_column and lift_blocks:      # 주석·인용·상자 글은 본문 줄 잇기에 섞이지 않게 떼어 둔다(R-24)
            try:
                heads = page_heads.candidates(lines, line_boxes)
                lines, line_boxes, blocks = side_blocks.lift(lines, line_boxes, proc_rgb)
            except Exception as e:  # noqa: BLE001 — 가려내지 못하면 예전처럼 본문으로 둔다
                logger.debug(f"따로 놓인 글 가려내기 생략: {e}")
    marked, marked_boxes = _join_sentence_wraps(_mark_paragraph_starts(lines, line_boxes), line_boxes)
    if anchors:   # 표 자리 표지 — 줄을 이은 뒤의 줄·상자로 높이를 맞춘다
        marked = _insert_anchors(marked, marked_boxes if len(marked_boxes) == len(marked) else None,
                                 proc_rgb.shape[0], anchors)
    full_text = "\n".join(marked)
    avg_conf = sum(confs) / len(confs) if confs else 0.0

    # MyOCR의 고도화된 한국어 정제기 적용
    if refine and full_text.strip():
        try:
            from core.korean_corrector import refine_korean_text
            full_text = refine_korean_text(full_text)
        except Exception as e:
            logger.debug(f"korean_corrector 적용 생략: {e}")

    # 자모 분리 감지
    jamo_split = has_jamo_decomposition(full_text)
    if jamo_split:
        avg_conf = 0.0

    return OCRResult(
        text=full_text,
        confidence=avg_conf,
        engine=OCREngine.RAPIDOCR,
        has_jamo_split=jamo_split,
        side_blocks=blocks,
        heads=heads,
    )


def smart_run(image: Image.Image, default_lang: str = "kor+eng", fast: bool = False, refine: bool = True,
              anchors: list[tuple[float, str]] | None = None, lift_blocks: bool = False) -> OCRResult:
    """
    로컬 OCR 진입점 — 한 번 읽고, 거의 영문인 쪽만 영문 모델로 다시 읽는다.

    한국어 모델은 'kor'·'kor+eng' 가 같은 모델이라 한국어 쪽은 다시 읽지 않는다.
    RapidOCR 이 없거나 실패하면 빈 결과(신뢰도 0)를 돌려준다 — 처리를 멈추지 않고,
    호출부가 저신뢰 쪽처럼 Vision 폴백하거나 '검토 필요'로 남긴다.
    """
    extra = {"anchors": anchors} if anchors else {}   # 표가 있는 쪽만 — 표 자리 표지(본문 제자리 배치)
    if lift_blocks:        # 결과의 side_blocks 를 자리에 넣을 줄 아는 호출부(ocr_gradio._finalize)만 켠다
        extra["lift_blocks"] = True

    def once():
        res = run(image, lang=default_lang, fast=fast, refine=refine, **extra)
        # 한글이 한 줄이라도 있으면 다시 읽지 않는다 — 영문 모델은 한글을 못 읽어, 영문이 대부분인
        # 참고문헌 쪽의 한글 항목이 통째로 사라졌다(실측: 한글 74자 → 0자). 한국어 모델도 영문을 읽는다
        if default_lang != "eng" and _mostly_english(res.text) and not re.search(r"[가-힣]{2}", res.text):
            res = run(image, lang="eng", fast=fast, refine=refine, **extra)
        return res

    try:
        return once()
    except Exception as e:
        # 일시 오류면 한 번 더 — 다른 작업과 겹치지 않게 혼자 읽는다.
        logger.warning(f"RapidOCR 판독 실패 — 한 번 더 읽음: {e}")
        try:
            with _RETRY_LOCK:
                return once()
        except Exception as e2:
            logger.warning(f"RapidOCR 판독 재시도 실패 — 신뢰도 0 으로 넘김: {e2}")
            return OCRResult(text="", confidence=0.0, engine=OCREngine.RAPIDOCR, has_jamo_split=False)


def _mostly_english(text: str) -> bool:
    """영문 글자가 영문+한글의 85% 를 넘는 쪽."""
    eng = sum(1 for c in text if ord(c) < 128 and c.isalpha())
    kor = sum(1 for c in text if "가" <= c <= "힣")
    return eng + kor > 0 and eng / (eng + kor) > 0.85
