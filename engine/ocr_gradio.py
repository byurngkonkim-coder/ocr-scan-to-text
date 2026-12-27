"""Gradio 웹 UI — OCR 스캔파일 텍스트추출 도구 (localhost:7860)"""
from __future__ import annotations
import contextvars
import glob
import html
import json
import os
import re
import sys
import time
import tempfile
import threading
import unicodedata
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, wait
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

try:
    import gradio as gr
except ImportError:
    print("Gradio가 설치되지 않았습니다.  pip install gradio")
    sys.exit(1)

from core import detector, pdf_splitter, quality_diagnoser, preprocessor
from core import rapidocr_engine, char_normalizer, postprocessor, writer
# vision 파사드 — config.json 의 vision_provider 에 따라 Gemini/Claude 라우팅.
# 기존 호출부 호환을 위해 claude_vision 이름으로 import 한다.
from core import vision as claude_vision
from core import spellcheck, figure_detector, llm_corrector, user_typos, reclean, typo_suspects, review_log
from core import remake_md, page_store, figure_enrich, layout_detect, object_place
from core import config, usage_tracker, blank_detector, storage_manager
from core import text_cleaner
from core import pdf_text_layer
from tools import agy_enrich, md_proof
from core import margin_detector
from core import hanja_gloss, number_spacing, page_heads, punct_spacing, side_blocks, spacing
from core import noise_rules, para_flow, toc_ebook, toc_headings, page_marks, notebooklm
import batch_runner
from core.types import FileResult, OutputFormat, PageResult, OCREngine

PREVIEW_PAGES = 3      # 빠른 미리보기 처리 페이지 수
WARN_SIZE_MB = 20

# 진행 기록에 쓰는 로컬 OCR 엔진 이름 (로컬 엔진은 RapidOCR 하나뿐)
LOCAL_OCR_NAME = "RapidOCR 한글 v5"
BATCH_MODE = "RapidOCR 우선"   # ② 일괄 처리는 비용 우선 고정 — 정확도 우선은 ① 단건만(사용자 결정 2026-10-15)
VISION_COST_PER_PAGE = 0.0011  # Gemini Vision 쪽당 평균 요금(USD) — usage_stats 2,287회 실측(2026-10-15)
# 마지막 스캔 처리 결과 — '검토 필요 쪽만 다시 읽기'용. 문서 전체를 정확도 우선으로 다시 돌리는 대신
# 그 쪽만 Vision 으로 읽어 바꾼다(사용자 결정 2026-10-15).
_LAST_REVIEW: dict = {}

# 사용자가 결과를 바로 찾는 고정 폴더(프로그램 루트/02_결과).
# storage/ 는 이력 관리용 보관소이고, 이쪽은 '작업 산출물' 자리다.
RESULTS_DIR = Path(__file__).resolve().parent.parent / "02_결과"

_CSS = """
/* 배색: 사용자 스타일 가이드 「미색 종이」(Raw/Skills/data/reference/web_style_guide.html) 토큰 */
:root, .gradio-container {
  --ocr-accent:#436186; --ocr-accent-soft:#eef2f6; --ocr-ink:#2f2b25; --ocr-title:#262320; --ocr-muted:#6b6458;
  --ocr-line:#ded7c9; --ocr-line-strong:#c7beae; --ocr-rule:#ded7c9; --ocr-card:#fbf9f4; --ocr-canvas:#f3efe7;
  --ocr-field:#f3efe7;
  --ocr-ok-bg:#dae8dd; --ocr-ok:#345641; --ocr-warn-bg:#f3e6c6; --ocr-warn:#775426;
  --ocr-err-bg:#f0ddd7; --ocr-err:#6e3b32;
  /* 글자 크기 단계 — 탭 안에서는 이 넷만 쓴다 */
  --fs-title:15px; --fs-body:13px; --fs-small:12px; --fs-btn:12.5px;
}
.dark {
  --ocr-accent:#7f9cbd; --ocr-accent-soft:#2c3038; --ocr-ink:#e3ddd1; --ocr-title:#f5f2eb; --ocr-muted:#a1988a;
  --ocr-line:#3a352e; --ocr-line-strong:#433d35; --ocr-rule:#3a352e; --ocr-card:#262320; --ocr-canvas:#191714;
  --ocr-field:#1f1d1a;
  --ocr-ok-bg:#243a2d; --ocr-ok:#b8d3be; --ocr-warn-bg:#4d371f; --ocr-warn:#e8d29e;
  --ocr-err-bg:#4a2a25; --ocr-err:#e2bdb3;
}
.gradio-container { max-width:none !important; margin:0 !important;
                    padding-left:28px !important; padding-right:28px !important; }

/* ── 머리말 ─────────────────────────────────────────────── */
.app-head { display:flex; justify-content:space-between; align-items:center; gap:16px;
            flex-wrap:wrap; padding:6px 2px 6px; }
.brand { display:flex; align-items:center; gap:12px; }
.brand-mark { width:34px; height:34px; border-radius:8px; background:var(--ocr-accent);
              display:grid; place-items:center; flex:none; }
.brand-mark svg { width:18px; height:18px; }
.app-title { font-size:1.35rem; font-weight:700; letter-spacing:-0.025em; color:var(--ocr-title);
             line-height:1.2; }
.app-sub   { color:var(--ocr-muted); font-size:var(--fs-small); margin-top:2px; }
.chips { display:flex; gap:6px; flex-wrap:wrap; }
.chip  { display:inline-flex; align-items:center; gap:6px; padding:4px 10px; border-radius:999px;
         font-size:var(--fs-small); font-weight:500; border:1px solid var(--ocr-line);
         color:var(--ocr-muted); background:var(--ocr-card); }
.chip::before { content:""; width:6px; height:6px; border-radius:50%; background:currentColor; opacity:.7; }
.chip.ok   { color:var(--ocr-ok); }
.chip.warn { color:var(--ocr-warn); }
.chip.err  { color:var(--ocr-err); }

/* ── 탭 ─────────────────────────────────────────────────── */
.tab-wrapper { border-bottom:1px solid var(--ocr-line) !important; margin-bottom:10px !important; }
[role=tab] { font-weight:600 !important; font-size:var(--fs-body) !important; }

/* ── 카드: 미색 면 + 1px 옅은 선 + 12px 모서리, 그림자 없음 ── */
.step-card { border:1px solid var(--ocr-line) !important; border-radius:12px !important;
             background:var(--ocr-card) !important; box-shadow:none !important;
             padding:16px 18px 18px !important; gap:12px !important;
             font-size:var(--fs-body); color:var(--ocr-ink); }
.step-card .form { background:transparent !important; border:0 !important; gap:12px !important;
                   box-shadow:none !important; }
.step-card .block { background:transparent !important; border:0 !important;
                    box-shadow:none !important; padding:0 !important; }
.step-card .html-container { padding:0 !important; }

/* 카드 제목 — 아래 1px 선 하나로 구획 */
.step-top   { padding-bottom:10px; border-bottom:1px solid var(--ocr-line); }
.step-head  { display:flex; align-items:center; gap:8px; }
.step-no    { width:20px; height:20px; border-radius:5px; background:var(--ocr-accent); color:#fbf9f4;
              display:inline-grid; place-items:center; font-size:11px; font-weight:700;
              font-variant-numeric:tabular-nums; flex:none; }
.step-title { font-size:var(--fs-title); font-weight:700; color:var(--ocr-title); letter-spacing:-0.015em; }
.step-hint  { font-size:var(--fs-small); color:var(--ocr-muted); margin:6px 0 0; max-width:62ch;
              line-height:1.6; text-wrap:pretty; }

/* 칸 이름(읽는 방식·저장 형식 등)과 보조 설명 — 작은 글자 */
.step-card [data-testid=block-info], .step-card .block-title { font-size:var(--fs-small) !important; }
.step-card [data-testid=block-info] { color:var(--ocr-muted) !important; font-weight:600 !important; }
.step-card .info, .step-card [data-testid=block-info] + p { font-size:var(--fs-small) !important; }

/* 선택지·파일 목록: 항목마다 상자 없이 글자 목록 */
.step-card fieldset label, .step-card .wrap > label {
  background:transparent !important; border:0 !important; border-radius:0 !important; box-shadow:none !important;
  padding:3px 2px !important; font-size:var(--fs-body) !important; }
.step-card fieldset label.selected, .step-card .wrap > label.selected {
  background:transparent !important; color:var(--ocr-accent) !important; font-weight:600; }
.batch-list .wrap { flex-direction:column; align-items:stretch; gap:0 !important;
                    border-top:1px solid var(--ocr-line); border-bottom:1px solid var(--ocr-line); }
.step-card .batch-list .wrap > label { font-size:var(--fs-small) !important; padding:5px 2px !important;
                                       border-bottom:1px solid var(--ocr-line) !important; }
.step-card .batch-list .wrap > label:last-child { border-bottom:0 !important; }
.step-card .batch-list .wrap > label.selected { font-weight:500; }
/* ② 탭 목록: 페이지 대신 목록 안에서만 스크롤 — 버튼은 목록 위에 있어 내려가지 않아도 된다 */
.batch-list .wrap:not(.default) { max-height:max(220px, calc(100vh - 620px)); overflow-y:auto; flex-wrap:nowrap; }
.queue-list .wrap:not(.default) { max-height:max(160px, calc(50vh - 240px)); }
.queue-status { max-height:max(140px, calc(50vh - 280px)); overflow-y:auto; }
.record-pick .wrap:not(.default) { max-height:360px; overflow-y:auto; flex-wrap:nowrap; }   /* ④ 기록 삭제 목록: 길면 스크롤 */

/* 입력칸·로그 — 입력이 필요한 칸만 상자 유지 */
.step-card textarea, .step-card input[type=text], .step-card .secondary-wrap {
  background:var(--ocr-field) !important; font-size:var(--fs-body) !important; }
.step-log textarea { font-size:var(--fs-small) !important; line-height:1.65 !important; }

/* 표(대기열 상태·기록·사용량): 바깥 상자 없이 줄만 */
.rec-table, .rec-table table, .rec-table th, .rec-table td,
.queue-status table, .queue-status th, .queue-status td { border-left:0 !important; border-right:0 !important; }
.rec-table { border-top:0; }
.rec-table table, .queue-status table { width:100%; border-collapse:collapse; font-size:var(--fs-small) !important;
                                        color:var(--ocr-ink); }
.rec-table th, .queue-status th { position:sticky; top:0; background:var(--ocr-card); text-align:left;
                                  font-weight:600; color:var(--ocr-muted); border-bottom:1px solid var(--ocr-line-strong); }
.rec-table th, .rec-table td, .queue-status th, .queue-status td {
  padding:5px 8px; border-bottom:1px solid var(--ocr-line); }
.rec-table th, .rec-table td, .queue-status th { white-space:nowrap; }

/* 파일 올리는 곳: 점선 1px */
.step-card button.boundedheight { border:1px dashed var(--ocr-line-strong) !important;
                                  border-radius:8px !important; background:var(--ocr-field) !important;
                                  font-size:var(--fs-small) !important; }
.step-card button.boundedheight:hover { border-color:var(--ocr-accent) !important; }
/* 비어 있는 결과 파일 칸: 큰 빈 상자 대신 한 줄 높이 */
.step-card .empty.large { min-height:48px !important; height:48px !important;
                          border:1px dashed var(--ocr-line) !important; border-radius:8px !important; }

/* 접이식(고급 설정 등): 카드 안에서는 위쪽 선 1개, 밖에서는 카드와 같은 모양 */
.block:has(> button.label-wrap) { border:1px solid var(--ocr-line) !important; border-radius:12px !important;
                                  background:var(--ocr-card) !important; box-shadow:none !important; }
.step-card .block:has(> button.label-wrap) { border:0 !important; border-top:1px solid var(--ocr-line) !important;
                                             border-radius:0 !important; padding-top:12px !important; }
button.label-wrap span { font-weight:600; font-size:var(--fs-body); }

/* ── 안내 문구: 상자 없이 작은 글자, 상태는 글자색으로 ───── */
.note { padding:0; border:0; background:transparent; font-size:var(--fs-small); line-height:1.6;
        color:var(--ocr-muted); }
.note.info { color:var(--ocr-muted); }
.note.ok   { color:var(--ocr-ok); }
.note.warn { color:var(--ocr-warn); font-weight:500; }
.note.err  { color:var(--ocr-err);  font-weight:600; }
.note b, .note strong { color:var(--ocr-ink); }
.note.warn b, .note.err b, .note.ok b { color:inherit; }
.note code { font-size:11.5px; word-break:break-all; }
.note ul, .note ol { margin:2px 0 0; }
.guide { font-size:var(--fs-small); line-height:1.7; color:var(--ocr-ink); }
.guide ol { margin:8px 0 6px 1.3em; padding:0; }
.guide li { margin:3px 0; }
.guide .muted { color:var(--ocr-muted); font-size:var(--fs-small); }
.guide a { color:var(--ocr-accent); font-weight:500; }
.step-card .prose, .step-card .prose p { font-size:var(--fs-small) !important; }

/* ── 진행바 ─────────────────────────────────────────────── */
.prog { padding:2px 0; }
.prog-top { display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px;
            font-size:var(--fs-body); color:var(--ocr-ink); font-weight:500; }
.prog-top .muted { color:var(--ocr-muted); font-size:var(--fs-small); margin-left:8px; font-weight:400; }
.prog-num { font-variant-numeric:tabular-nums; font-weight:600; }
.prog-track { background:var(--ocr-line); border-radius:4px; height:6px; overflow:hidden; }
.prog-fill  { height:100%; background:var(--ocr-accent); transition:width .4s ease; }
.prog-fill.done { background:var(--ocr-ok); }
.prog-idle { color:var(--ocr-muted); }

/* ── 저장 현황 숫자: 바깥 상자 없이 세로 구분선만 ───────── */
.stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); }
.stat  { padding:4px 14px; }
.stat:first-child { padding-left:0; }
.stat + .stat { border-left:1px solid var(--ocr-line); }
.stat b    { display:block; font-size:1.3rem; font-weight:700; color:var(--ocr-title);
             font-variant-numeric:tabular-nums; letter-spacing:-0.02em; }
.stat span { font-size:var(--fs-small); color:var(--ocr-muted); }

.warn-panel     { color:var(--ocr-warn); font-size:var(--fs-small); padding:0; margin:4px 0; }
.continue-panel { color:var(--ocr-ok);   font-size:var(--fs-small); padding:0; margin:4px 0; }

/* ── 버튼: 작게, 글자 폭만큼 — 한 줄의 버튼은 가로로 나열 ── */
button { transition:background-color .2s ease, border-color .2s ease, box-shadow .2s ease; }
button:active { transform:translateY(1px); }
footer { display:none !important; }   /* Gradio 기본 하단 문구 — 스크롤만 늘린다 */
.step-card button.lg, .step-card button.md, .step-card button.sm {
  flex:0 0 auto !important; width:auto !important; min-width:0 !important; align-self:flex-start;
  min-height:30px !important; padding:5px 12px !important; font-size:var(--fs-btn) !important;
  font-weight:600 !important; border-radius:8px !important; white-space:nowrap; }
.step-card .row:has(> button) { flex-wrap:wrap !important; gap:6px !important; align-items:center; }
.step-card button.primary:hover { box-shadow:0 6px 14px -8px rgb(67 97 134 / .55); }
"""

_THEME = gr.themes.Base(
    primary_hue=gr.themes.colors.slate,
    neutral_hue=gr.themes.colors.stone,
    radius_size=gr.themes.sizes.radius_md,
    font=["Pretendard Variable", "Pretendard", "Malgun Gothic", "Apple SD Gothic Neo", "system-ui", "sans-serif"],
    font_mono=["D2Coding", "Consolas", "ui-monospace", "monospace"],
).set(
    body_background_fill="#f3efe7", body_background_fill_dark="#191714",
    body_text_color="#2f2b25", body_text_color_dark="#e3ddd1",
    body_text_size="13px", input_text_size="13px", checkbox_label_text_size="13px",
    block_label_text_size="12px", block_title_text_size="12px", block_info_text_size="12px",
    block_title_text_color="#6b6458", block_title_text_color_dark="#a1988a",
    block_info_text_color="#6b6458", block_info_text_color_dark="#a1988a",
    color_accent="#436186", color_accent_soft="#eef2f6", color_accent_soft_dark="#2c3038",
    border_color_accent="#436186", border_color_accent_dark="#7f9cbd",
    border_color_primary="#ded7c9", border_color_primary_dark="#3a352e",
    block_border_width="0px", block_shadow="none", block_shadow_dark="none",
    block_background_fill="#fbf9f4", block_background_fill_dark="#262320",
    form_gap_width="0px",
    input_background_fill="#f3efe7", input_background_fill_dark="#1f1d1a",
    input_border_color="#c7beae", input_border_color_dark="#433d35", input_border_width="1px",
    input_border_color_focus="#436186", input_border_color_focus_dark="#7f9cbd",
    checkbox_background_color_selected="#436186", checkbox_background_color_selected_dark="#7f9cbd",
    checkbox_border_color_selected="#436186", checkbox_border_color_selected_dark="#7f9cbd",
    checkbox_border_color="#c7beae", checkbox_border_color_dark="#433d35",
    checkbox_label_background_fill="transparent", checkbox_label_background_fill_dark="transparent",
    checkbox_label_background_fill_selected="transparent",
    checkbox_label_background_fill_selected_dark="transparent",
    checkbox_label_border_width="0px",
    slider_color="#436186", slider_color_dark="#7f9cbd",
    table_border_color="#ded7c9", table_border_color_dark="#3a352e",
    table_even_background_fill="#fbf9f4", table_even_background_fill_dark="#262320",
    table_odd_background_fill="#f3efe7", table_odd_background_fill_dark="#1f1d1a",
    button_border_width="1px",
    button_large_text_size="12.5px", button_medium_text_size="12.5px", button_small_text_size="12.5px",
    button_large_padding="5px 12px", button_medium_padding="5px 12px", button_small_padding="5px 12px",
    button_primary_background_fill="#436186", button_primary_background_fill_hover="#364f6e",
    button_primary_background_fill_dark="#56769c", button_primary_background_fill_hover_dark="#436186",
    button_primary_text_color="#fbf9f4", button_primary_text_color_dark="#fbf9f4",
    button_primary_border_color="#436186", button_primary_border_color_dark="#56769c",
    button_secondary_background_fill="#fbf9f4", button_secondary_background_fill_dark="#262320",
    button_secondary_background_fill_hover="#ece7dd",
    button_secondary_background_fill_hover_dark="#322e28",
    button_secondary_text_color="#2f2b25", button_secondary_text_color_dark="#e3ddd1",
    button_secondary_border_color="#c7beae", button_secondary_border_color_dark="#433d35",
    button_secondary_border_color_hover="#a1988a",
    button_cancel_background_fill="#f0ddd7", button_cancel_background_fill_dark="#4a2a25",
    button_cancel_background_fill_hover="#e8cdc5", button_cancel_background_fill_hover_dark="#5a332c",
    button_cancel_text_color="#6e3b32", button_cancel_text_color_dark="#e2bdb3",
    button_cancel_border_color="#d9b8ae", button_cancel_border_color_dark="#6e3b32",
)


# ══════════════════════════════════════════════════════════════════════════════
# 유틸
# ══════════════════════════════════════════════════════════════════════════════

def _fmt_elapsed(seconds: float) -> str:
    s = int(seconds)
    return f"{s}초" if s < 60 else f"{s // 60}분 {s % 60}초"


class _CleanCheckpoint:
    """정제 청크를 02_결과/ 에 즉시 기록하는 복구용 체크포인트.

    기존에는 전 구간 정제가 끝나야 파일이 한 번 쓰였다. 그래서 중간에 끊기면
    (브라우저 종료·API 정지·네트워크 대기) 이미 정제된 구간까지 전부 소실됐다.
    여기서는 구간이 끝날 때마다 '{원본명}_정제중.{fmt}' 에 append·flush 하고,
    정상 완료 시 최종 본문으로 '{시각}_{원본명}.{fmt}' 를 확정한 뒤 중간 파일을
    지운다. 끊기면 _정제중 파일이 그대로 남아 손으로 회수할 수 있다.

    (최종 파일을 따로 쓰는 이유: 페이지 넘김 어절 결합 등 마지막 전체 후처리는
     전 구간이 모인 뒤에야 적용되므로, 중간 파일은 어디까지나 복구본이다.)
    """

    def __init__(self, stem: str, fmt: OutputFormat, suffix: str = "정제중"):
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        self.stem = stem
        self.ext  = fmt.value
        self.path = RESULTS_DIR / f"{stem}_{suffix}.{self.ext}"
        # 같은 이름이 이미 있으면 그 파일은 건드리지 않고 이 실행은 시각 붙은 이름을 쓴다 — 앞 실행이 끊겨
        # 남긴 복구본을 0바이트로 덮어쓰던 결함, 이름(stem)이 같은 책 두 권이 동시에 돌 때 열린 파일
        # 이름 바꾸기가 WinError 32 로 실패하거나 두 책 쪽이 한 파일에 섞이던 결함(감사 18번)
        if self.path.exists():
            try:
                if self.path.stat().st_size:
                    raise OSError("앞 실행의 복구본")
                self.path.unlink()          # 빈 찌꺼기는 지우고 같은 이름을 쓴다
            except OSError:
                ts = time.strftime('%Y%m%d_%H%M%S')
                self.path = RESULTS_DIR / f"{stem}_{suffix}_{ts}.{self.ext}"
                k = 2
                while self.path.exists():
                    self.path = RESULTS_DIR / f"{stem}_{suffix}_{ts}_{k}.{self.ext}"
                    k += 1
        self._fh  = open(self.path, "x", encoding="utf-8")
        _CleanCheckpoint.live.add(self.path)

    # 지금 쓰고 있는 복구본 — 같은 책의 다른 처리가 이어받지 않게(_resume_pages)
    live: set[Path] = set()

    def append(self, chunk: str) -> None:
        self._fh.write(chunk + "\n\n")
        self._fh.flush()

    def finish(self, final_text: str) -> Path:
        """정상 완료 — 최종 본문 확정. 확정된 경로를 돌려준다."""
        self.close()
        final = RESULTS_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{self.stem}.{self.ext}"
        final.write_text(
            final_text if final_text.endswith("\n") else final_text + "\n",
            encoding="utf-8")
        self.path.unlink(missing_ok=True)
        return final

    def close(self) -> None:
        _CleanCheckpoint.live.discard(self.path)
        try:
            self._fh.close()
        except Exception:
            pass


def _publish_to_results(out_path: Path, stem: str) -> Path:
    """정제를 안 한 결과물도 02_결과/ 에 사본을 남긴다. 실패는 호출부가 기록한다."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    dest = RESULTS_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{stem}{out_path.suffix}"
    dest.write_bytes(Path(out_path).read_bytes())
    return dest


def _finalize_results(ckpt: "_CleanCheckpoint | None", cleaned_text: str | None,
                      out_path: Path, stem: str,
                      logs: list[str] | None = None, md_src: Path | None = None) -> Path | None:
    """최종 산출물을 02_결과/ 에 확정하고 그 경로를 돌려준다(실패 시 None + logs 경고).
    md_src 가 있으면(저장 형식 txt+md) 같은 이름의 .md 짝을 옆에 둔다."""
    try:
        if ckpt is not None and cleaned_text:
            final = ckpt.finish(cleaned_text)
        else:
            if ckpt is not None:
                ckpt.close()   # 정제 결과가 비었으면 _정제중 파일을 증거로 남겨 둔다
            final = _publish_to_results(out_path, stem)
    except Exception as e:
        # 조용히 넘기면 화면의 '저장 위치'가 임시 폴더를 가리킨다 — 반드시 표면화
        if logs is not None:
            logs.append(f"  ⚠ 02_결과 폴더에 결과를 저장하지 못했습니다(아래 경로는 임시 사본): {e}")
        return None
    _place_md_pair(final, md_src, logs)
    return final


# ①·② 탭 저장 형식 선택지 — (화면 표시, 값). 기본은 txt, MD 가 필요하면 짝(txt+md)이나 MD만.
_FMT_CHOICES = [("텍스트 (.txt)", "txt"), ("텍스트 + MD (.txt·.md 짝)", "txt+md"), ("MD만 (.md)", "md")]


def _parse_fmt(fmt: str) -> tuple[OutputFormat, bool]:
    """저장 형식 선택 → (주 결과 형식, .md 짝도 만들지). 'txt+md' 는 .txt 가 주 결과(처리 기록)."""
    if fmt == "txt+md":
        return OutputFormat.TXT, True
    return (OutputFormat.MD if fmt == "md" else OutputFormat.TXT), False


def _md_pair_source(file_path: Path, result: FileResult, tmp_dir: Path, text: str | None = None) -> Path:
    """txt+md 짝의 .md 원본을 임시 폴더에 만든다 — 본문(정제 결과·txt 원문)이 있으면 .txt 와 같은 글자,
    없으면(정제 끈 쪽 단위 출력) 기존 MD 서식(## 페이지 N·문서 정보)."""
    if text is not None:
        return writer.write_plain(file_path, text, tmp_dir / "md", OutputFormat.MD)
    return writer.write(result, tmp_dir / "md", OutputFormat.MD)


def _place_md_pair(final: Path, md_src: Path | None, logs: list[str] | None) -> None:
    if md_src is None:
        return
    try:
        final.with_suffix(".md").write_bytes(Path(md_src).read_bytes())
    except Exception as e:   # 짝이 없다는 걸 숨기면 .md 를 찾다 헤맨다 — 표면화
        if logs is not None:
            logs.append(f"  ⚠ .md 짝 파일을 만들지 못했습니다(.txt 는 저장됨): {e}")


def _save_notebooklm_parts(final: Path | None, md: str | None, logs: list[str]) -> None:
    """NotebookLM 소스 한도를 넘는 큰 책 — 결과 옆 '{결과이름}_NotebookLM분할/' 에 장 경계로 나눈 MD 조각.
    결과 파일은 그대로 둔다(처리 기록·재교정·원문 사본이 결과 파일 1개 기준)."""
    if final is None or not md:
        return
    parts = notebooklm.split_parts(md, notebooklm.MAX_WORDS)
    if not parts:
        return
    d = final.parent / f"{final.stem}_NotebookLM분할"
    try:
        d.mkdir(exist_ok=True)
        for i, p in enumerate(parts, 1):
            (d / f"{final.stem}_{i}of{len(parts)}.md").write_text(p, encoding="utf-8")
        logs.append(f"  📚 NotebookLM 한도(소스당 약 50만 단어)를 넘어 {len(parts)}개로 나눔 — "
                    f"NotebookLM 에는 {d.name}/ 의 파일을 올리세요")
    except Exception as e:   # 조각이 없다는 걸 숨기면 큰 파일을 그대로 올려 뒷부분이 빠진다 — 표면화
        logs.append(f"  ⚠ NotebookLM 용 나눈 파일을 만들지 못했습니다(결과 파일은 저장됨): {e}")


def _result_files(path: Path | None) -> list[str] | str | None:
    """결과 칸에 보낼 파일 — .md 짝이 있으면 둘 다."""
    if path is None:
        return None
    pair = Path(path).with_suffix(".md")
    if Path(path).suffix == ".txt" and pair.exists():
        return [str(path), str(pair)]
    return str(path)


def _read_toc(originals: list[str], raws: list[str]) -> tuple[list[dict], list[int], list[str], dict]:
    """차례를 읽고 본문 제목을 표시한다 — (차례 항목, 차례 쪽 자리, 제목을 표시한 쪽 글, 통계). 없으면 항목이 [].
    순서: ① 번호형 전자책 차례('001 제목') ② 쪽번호 있는 차례(toc_headings) ③ 쪽번호 없는 전자책 차례(R-20).
    ①·③은 머리글을 떼기 전 원문(originals)에서 읽는다 — 되풀이되는 차례 줄('PART 1.')을 머리글로 보고 지운다."""
    stats: dict = {}
    entries, idx = toc_ebook.extract_serial(originals)
    if entries:
        marked = toc_ebook.mark_serial(raws, entries, idx, stats)
        if toc_ebook.good_enough(stats, entries):
            return entries, idx, marked, stats
    for read, src in ((toc_headings.extract_toc_text, raws), (toc_ebook.extract_titled, originals)):
        entries, idx = read(src)
        if not entries:
            continue
        toc_ebook.body_spacing(entries, raws, idx)
        toc_ebook.tidy_titles(entries)
        stats = {}
        if read is toc_ebook.extract_titled:
            marked = toc_ebook.mark_titled(text_cleaner.mark_headings, raws, entries, idx, stats)
        else:
            marked = text_cleaner.mark_headings(raws, entries, idx, stats)   # 표 자리 표지를 제목에 묶지 않게 보호
        if read is toc_headings.extract_toc_text or toc_ebook.good_enough(stats, entries):
            return entries, idx, marked, stats
    return [], [], raws, {}


def _toc_prepass(content_pages: list[PageResult]) -> tuple[list[str], dict | None]:
    """정제 전 차례 기준 장·절 정비 — (정제에 넣을 쪽 글들, iter_clean 의 toc 인자).

    쪽 교정(_correct_text 의 postprocessor 줄 잇기)이 차례 줄('1. 혼돈에서 탈출한다·15 2. 신뢰할 수 있는…')과
    본문 제목 줄('스펜서 존슨 자신의 길을 찾는다')을 앞뒤 줄에 붙여 버리므로, 줄이 살아 있는 OCR 원문(raw_text)에서
    차례를 읽고 제목을 '# 제목' 으로 표시한 뒤 그 쪽만 교정을 다시 한다(제목 줄은 줄 잇기에서 보호).
    차례 쪽은 결과 맨 앞 목록(MD)으로 옮기므로 차례 항목을 빼고 함께 실린 문장만 남긴다.
    차례가 없으면 (교정본 그대로, None)."""
    texts = [p.corrected_text for p in content_pages]
    # 쪽 머리글('I.자신의 길을 찾는다 17')을 먼저 뗀다 — 남아 있으면 장 제목이 그 줄에 먼저 붙는다(정제가 할 일을 앞당김)
    raws = text_cleaner.strip_running_headers([p.raw_text or "" for p in content_pages])
    raws, _ = noise_rules.strip_fuzzy_headers(raws)
    entries, toc_idx, marked, stats = _read_toc([p.raw_text or "" for p in content_pages], raws)
    from_toc, note = len(entries), None
    marked, entries = page_heads.apply(marked, [p.heads for p in content_pages], entries, set(toc_idx))   # 뼈대(R-25)
    if not entries:
        return texts, None
    if len(entries) > from_toc:
        note = (f"차례 {from_toc}개에 쪽 모양으로 찾은 소제목 {len(entries) - from_toc}개를 더함" if from_toc
                else f"차례 쪽이 없어 글자 크기와 자리로 제목 {len(entries)}개를 찾아 차례를 세움")
    for i, (p, before, after) in enumerate(zip(content_pages, raws, marked)):
        if after == before and i not in toc_idx:
            continue
        if p.raw_text == p.corrected_text:    # txt 입력은 교정이 따로 없다
            texts[i] = after
            continue
        # 쪽 교정은 '#' 을 지운다 — 제목 줄은 그대로 두고 그 사이 본문 덩어리만 교정한다
        texts[i] = text_cleaner.keep_headings(lambda t, p=p: _recorrect(t, p), after)
    return texts, {"entries": entries, "stats": stats, "note": note}


def _recorrect(text: str, page: PageResult, llm_correct: bool = False, llm_budget: int = 0) -> str:
    """쪽 원문 조각을 처음 읽을 때와 같은 교정 체인으로(_finalize·_finalize_digital). 유료 LLM 교정은 켠 때만.
    표 자리 표지(⟨TABLE:쪽-번호⟩)는 교정·줄 잇기에 넣지 않는다."""
    if page.engine == OCREngine.PDF_TEXT:
        return postprocessor.process_full(text, engine=OCREngine.PDF_TEXT.value)
    parts = figure_detector.TABLE_TOKEN_RE.split(text)
    out = []
    for k in range(0, len(parts), 3):
        chunk = _correct_text(parts[k], page.engine.value, llm_correct, llm_budget)
        if chunk.strip():
            out.append(chunk)
        if k + 2 < len(parts):
            out.append(figure_detector.table_token(int(parts[k + 1]), int(parts[k + 2])))
    return "\n\n".join(out)


def _save_page_file(stem: str, pages: list[PageResult], meta: dict, logs: list[str],
                    path: Path | None = None) -> Path | None:
    """쪽 원문 파일(1차 산출물)을 보관소에 쓴다 — 결과 이름이 정해지기 전이라 임시 이름으로(path 를 주면 그 파일을
    다시 쓴다). 못 써도 처리는 계속한다: 결과는 나오되 후처리를 다시 돌리려면 다시 OCR 해야 한다는 것을 알린다."""
    path = path or storage_manager.page_file_path(f"{stem}_{os.getpid()}_{threading.get_ident()}_읽는중")
    try:
        return page_store.save(path, pages, meta)
    except Exception as e:
        logs.append(f"  ⚠ 쪽 원문 파일을 저장하지 못했습니다(후처리를 다시 하려면 다시 OCR 해야 합니다): {e}")
        return None


def _refine(pages: list[PageResult], front_matter: bool, out_fmt: OutputFormat, logs: list[str],
            info: dict, on_chunk=None, source: str = "scan", local: bool = True):
    """문서 전체 정제(후처리) — 쪽 교정본 → (주 결과 글, .md 짝 글, 정제 보고, 강등 안내).
    제너레이터: 구간이 끝날 때마다 (끝난 구간, 전체 구간)을 내고, 끝나면 위 네 값을 돌려준다(StopIteration.value).
    전체 처리(스캔·디지털 PDF·txt)·검토 필요 쪽 다시 읽기·재처리 도구(쪽 원문 파일에서 다시 만들기)가 같은 순서를 쓴다:
    차례 미리 찾기 → 정제 → 분량 가드 → 표 넣기 → 차례 목록·쪽 표지·문서 정보.
    info: {name: 원본 파일명, pages: PDF 쪽 수}. 정제본이 없으면(오류·분량 급감) 글 두 칸은 None.
    source 로 갈리는 것 — 'scan'(OCR 로 읽은 쪽) · 'digital'(PDF 내장 글자: 한글 교정기를 여기서 1번, 장절 책을 위해
    원문 줄도 넘김) · 'txt'(이미 읽은 본문: 쪽 표지 없음). local=True 는 내장 규칙(유료 API 0)."""
    content_pages = [p for p in pages if not p.is_blank]
    crep: dict = {}     # 이 실행의 정제 보고서(여러 파일 동시 처리 시 전역 보고서는 섞인다)
    pages_in, toc = _toc_prepass(content_pages)   # 차례 기준 장·절 제목('#') — 쪽 줄 잇기 전 원문에서
    if source == "digital" and local:   # txt 는 이미 교정된 본문 — 두 번 돌리지 않는다
        # 내장 글자는 OCR 경로(_finalize)의 한글 교정기를 거치지 않았다 → 여기서 1번만
        from core.korean_corrector import refine_korean_text
        pages_in = [user_typos.apply(refine_korean_text(t))[0] for t in pages_in]
    clean_gen = text_cleaner.iter_clean(
        pages_in,
        drop_front_matter=front_matter,
        on_chunk=on_chunk,
        report_out=crep,
        local=local,
        # 장절 책(성경)은 줄 잇기 전 원문 줄로 장·절을 세운다(R-15) — 디지털 PDF 만
        raw_pages=[p.raw_text for p in content_pages] if source == "digital" else None,
        toc=toc,
        # 차례가 없는 책 — 줄 잇기 전 원문에서 장 표제 쪽의 여러 줄 제목을 읽어 둔다
        plates=None if toc else text_cleaner.plate_titles([p.raw_text or "" for p in content_pages]),
        flow=para_flow.read_flow([p.raw_text or "" for p in content_pages]) if source == "scan" else None,
    )
    try:
        while True:
            yield next(clean_gen)
    except StopIteration as stop:
        cleaned_text = stop.value or ""
    except Exception as e:   # 정제 오류 하나로 OCR 결과까지 잃지 않게 — 정제 없이 저장한다
        cleaned_text = None
        logs.append(f"  ⚠️ 문장 정제 미적용 — 정제 오류로 원문 그대로 저장 ({type(e).__name__}: {e})")
    finally:
        clean_gen.close()    # 중단되면 아직 안 보낸 구간을 취소한다
    scan = source == "scan"
    cleaned_text = _shrink_guard([p.corrected_text for p in content_pages] if scan else pages_in, cleaned_text,
                                 logs, front_matter)
    if cleaned_text:   # 표 자리 표지 → Markdown 표 (정제 경로가 표를 통째로 버리던 결함)
        cleaned_text = writer.place_tables(cleaned_text, pages)
    if cleaned_text:
        logs.append(f"  📝 문장 정제 완료 ({len(cleaned_text):,}자" + (", 마커 없는 클린 텍스트)" if scan else ")"))
    _crep = crep or None
    clean_note = _clean_degrade_note(_crep)
    if clean_note:
        logs.append(f"  ⚠️ {clean_note}")
    if _crep:   # 부속물 제거·지어낸 문장 등 확인할 경고 — 강등 건은 위 개수 줄로 대신한다
        logs.extend(f"  ⚠ {w}" for w in _crep["warnings"] if "강등" not in w)
    cleaned_text, cleaned_md = _structured_texts(
        cleaned_text, _crep, out_fmt, logs,
        # txt 입력의 '쪽'은 문단 묶음일 뿐이라 쪽 표지를 넣지 않는다
        None if source == "txt" else [(p.page_num, p.corrected_text) for p in content_pages], info)
    return cleaned_text, cleaned_md, crep, clean_note


def _correct_pages(pages: list[PageResult], llm_correct: bool = False, llm_budget: int = 0,
                   logs: list[str] | None = None) -> None:
    """쪽 교정(후처리의 첫 단계) — 1차가 판독 원문만 남긴 쪽에 교정본을 채운다(intent 2026-11-10).
    이미 교정본이 있는 쪽(유료 교정본이 저장된 쪽·옛 복구본에서 되살린 쪽)과 빈 쪽은 그대로 둔다 —
    두 번 교정하면 띄어쓰기를 다시 붙이기도 한다. 교정 오류는 그 쪽만 판독 원문 그대로 두고 알린다."""
    for p in pages:
        if p.is_blank or p.corrected_text or not p.raw_text:
            continue
        try:
            p.corrected_text = _recorrect(p.raw_text, p, llm_correct, llm_budget)
        except Exception as e:   # 교정 오류 하나로 읽은 쪽을 잃지 않게
            p.corrected_text = p.raw_text
            if logs is not None:
                logs.append(f"  ⚠ p.{p.page_num}: 쪽 교정 오류 — 판독 원문 그대로 둠 ({type(e).__name__}: {e})")


_NAME_STAMP_RE = re.compile(r'^\d{8}_\d{6}_')                     # 02_결과 시각 접두
_NAME_TAIL_RE = re.compile(r'^(?:\d{8}|원문|미완|OCR중|정제중|정제완료|기울기 보정|v\d+)$')   # 파일명 끝의 날짜·상태·판 번호 칸


_PROOF_LOCK = threading.Lock()     # 문자 인식을 네 개씩 돌린다 — 여러 책을 함께 처리할 때 겹치지 않게


def _proofread(pdf: Path, pages: list[PageResult], texts: tuple[str | None, str | None], logs: list[str],
               reads: dict | None = None):
    """정제가 끝난 글의 띄어쓰기·빠진 문장부호·잘못 읽은 글자를 바로잡는다 — 윈도우 문자 인식으로 같은 쪽을 한 번 더 읽어
    둘 이상이 같고 문장도 나아질 때만(tools/md_proof, 무료·외부 전송 없음). 쪽 표지 [p.N] 로 쪽을 맞추므로 맨 끝에 한다.
    RapidOCR 로 읽은 쪽만 — Vision·내장 글자는 문자 인식보다 정확하다. 못 하면 받은 글 그대로.
    제너레이터: 기다리는 동안 값 없이 내고, 끝나면 (고친 글들, 판독 — 다시 쓸 때 reads 로)을 돌려준다."""
    mine = {str(p.page_num) for p in pages if p.engine == OCREngine.RAPIDOCR and not p.is_blank}
    if not mine or not any(texts) or pdf.suffix.lower() != ".pdf" or not config.get_proofread():
        return texts, reads
    stop = threading.Event()
    pool = ThreadPoolExecutor(1)

    def read():
        while not _PROOF_LOCK.acquire(timeout=1):
            if stop.is_set():
                return None
        try:
            if stop.is_set() or not md_proof.available():
                return None
            with tempfile.TemporaryDirectory(prefix="ocr_proof_", ignore_cleanup_errors=True) as tmp:
                return md_proof.read_pages(pdf, Path(tmp) / "read.json", SimpleNamespace(exists=stop.is_set))
        finally:
            _PROOF_LOCK.release()
    try:
        if reads is None:
            job = pool.submit(read)
            while not job.done():
                yield
                wait([job], timeout=1)
            reads = job.result()
        if not reads:
            logs.append("  ⚠ 띄어쓰기·맞춤법 대조 교정을 건너뜀 — 윈도우 한국어 문자 인식을 쓸 수 없음")
            return texts, None
        use = {n: r for n, r in reads.items() if n in mine}
        out, last = [], None
        for text in texts:
            if not text:
                out.append(text)
                continue
            new, last = md_proof.proof(text, use)
            if why := md_proof.damage(text, new, last):
                logs.append(f"  ⚠ 띄어쓰기·맞춤법 대조 교정을 되돌림 — {'; '.join(why)}")
                return texts, reads
            out.append(new)
        n = Counter(d["종류"] for d in last["done"])
        logs.append(f"  ✍ 같은 쪽을 한 번 더 읽어 띄어쓰기 {last['spaces']}곳·빠진 부호 {n['부호']}곳·글자 {n['글자']}곳 바로잡음")
        return tuple(out), reads
    except Exception as e:     # 교정 때문에 결과를 잃지 않게
        logs.append(f"  ⚠ 띄어쓰기·맞춤법 대조 교정 실패 — 정제본 그대로 저장 ({type(e).__name__}: {e})")
        return texts, reads
    finally:
        stop.set()             # 중단(제너레이터 close) — 읽던 묶음까지만
        pool.shutdown(wait=False, cancel_futures=True)


def _book_name(file_name: str, front: str = "") -> tuple[str, str]:
    """파일명 '책제목_저자' → (책 제목, 저자). 끝의 날짜·상태 칸은 떼고, 칸이 하나면 저자는 ''.
    front(책 앞쪽 글)에 첫 칸이 '○○ 지음'·'지은이 ○○' 로 나오면 '저자_책제목' 파일명으로 보고 바꾼다
    (마이클포터_경쟁전략 → 저자: 경쟁전략 으로 나왔다, 2026-11-06)."""
    parts = _NAME_STAMP_RE.sub("", Path(file_name).stem).split("_")
    while len(parts) > 1 and _NAME_TAIL_RE.match(parts[-1].strip()):
        parts.pop()
    if len(parts) > 1 and re.fullmatch(r'\d{8}', parts[0]):   # '20261225_내인생의책_공병호_v01'(동영상을PDF로) — 저자가 'v01' 로 나왔다
        parts.pop(0)
    if len(parts) > 1 and parts[-1].isdigit():                # '…잠언3000_2' — 나눈 책의 번호이지 저자가 아니다
        return " ".join(parts), ""
    if len(parts) == 2 and front:
        flat, first = re.sub(r'\s+', '', front), re.sub(r'\s+', '', parts[0])
        if first and (first + "지음" in flat or "지은이" + first in flat):
            return parts[1], parts[0]
    return (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else (parts[0], "")


def _doc_header(info: dict, note: str | None) -> list[str]:
    """맨 앞 문서 정보 줄(기호 없이) — NotebookLM 이 출처·쪽 표지 뜻을 알게. 지어낸 내용은 넣지 않는다."""
    title, author = _book_name(info["name"], info.get("front", ""))
    # 책정보 파일(02_결과/_재처리/_책정보 — 원본 PDF·인터넷에서 사람이 확인한 정보)이 있으면 그것을 쓴다
    title, author = info.get("book") or title, info.get("author") or author
    basis = f" ({info['basis']})" if info.get("basis") else " (파일명 기준 추정)"
    pages = f" · PDF {info['pages']}쪽" if info.get("pages") else ""
    return ["스캔본 OCR 텍스트 전문(요약·생성 문장 없음)",
            f"책: {title}" + (f" · 저자: {author}" if author else "") + basis,
            f"원본 파일: {info['name']}{pages} · 처리일 {time.strftime('%Y-%m-%d')}"]\
        + ([f"장·절: {note}"] if note else []) \
        + (["쪽 표지: [p.N] 줄 뒤의 글은 원본 PDF N쪽 내용"] if info.get("pages") else [])


def _structured_texts(text: str | None, crep: dict | None, out_fmt: OutputFormat,
                      logs: list[str], pages: list[tuple[int, str]] | None = None,
                      info: dict | None = None) -> tuple[str | None, str | None]:
    """정제본 → (주 결과 글, .md 짝 글). 정제가 차례를 찾았으면(toc_headings) MD 는 맨 앞 차례 목록 + '#' 장·절
    제목, TXT 는 같은 글에서 '#'·목록 기호만 뺀다. 차례가 없으면 둘 다 정제본 그대로(예전과 같다).
    pages(PDF 쪽번호, 쪽 원문)가 있으면 쪽이 바뀌는 자리마다 [p.N] 표지 — MD·TXT 같게(page_marks).
    info({name: 원본 파일명, pages: PDF 쪽 수})가 있으면 맨 앞에 문서 정보 — MD 는 인용 블록, TXT 는 기호 없이."""
    if not text:
        return text, text
    if pages:
        text, st = page_marks.mark_pages(text, pages)
        logs.append(f"  📄 쪽 표지 {st['found']}개"
                    + (f" · 못 찾은 쪽 {len(st['missing'])}개(정제에서 지운 표지·광고 쪽 등)" if st["missing"] else ""))
    note = (crep or {}).get("toc_note")
    if note:
        logs.append(f"  📑 {note}")
    entries = (crep or {}).get("toc_entries") or []
    if entries:
        md = toc_headings.to_markdown(text.strip(), entries) + "\n"
        txt = toc_headings.to_text(text.strip(), entries) + "\n"
    else:
        md = txt = text
    txt = object_place.drop_empty(txt)
    if info:
        head = _doc_header({**info, "front": (text or "")[:5000]}, note)
        md = "\n".join([f"> **문서 정보** — {head[0]}"] + [f"> - {l}" for l in head[1:]]) + "\n\n" + md
        txt = "\n".join([f"문서 정보 — {head[0]}"] + head[1:]) + "\n\n" + txt
    return (md if out_fmt == OutputFormat.MD else txt), md


def _save_review(results_path: Path | None, content_pages: list, cleaned_text: str | None,
                 crep: dict) -> str:
    """02_결과/_검수기록/ 에 단계별 글자 수·정제 보고를 남기고 요약 줄을 돌려준다.
    기록을 못 남겨도 결과는 이미 저장됐으므로 경고 줄만 낸다."""
    if results_path is None or not cleaned_text:
        return ""
    try:
        path = review_log.save(results_path, [p.raw_text for p in content_pages],
                               [p.corrected_text for p in content_pages], cleaned_text,
                               list(crep.get("warnings", [])))
    except Exception as e:
        return f"   ⚠ 검수기록을 남기지 못했습니다: {type(e).__name__}: {e}"
    return f"   🧾 검수기록: {path.parent.name}/{path.name}"


# ── ② 일괄 처리 파일 고르기 · 대기열 ─────────────────────────────────────────

def _batch_visible(rows, query, status) -> list[dict]:
    """검색어(이름 일부)·상태 필터로 좁힌 목록. '전체'는 대기·처리 중도 보인다."""
    q = (query or "").strip().lower()
    return [r for r in rows if q in r["name"].lower() and status in ("전체", r["status"])]


def _batch_sel_html(rows, sel) -> str:
    picked = [r for r in rows if r["name"] in set(sel)]
    if not picked:
        return "<div class='note'>고른 파일 없음</div>"
    pages = sum(r["pages"] or 0 for r in picked)
    unknown = sum(not r["pages"] for r in picked)
    tail = f" (쪽수 모름 {unknown}개 제외)" if unknown else ""
    return f"<div class='note info'><b>{len(picked)}개 · {pages:,}쪽</b> 선택{tail}</div>"


def _queue_view(sel, note=""):
    """대기열 체크 목록 갱신 — 남아 있는 항목의 체크는 유지한다."""
    choices = batch_runner.queue_choices()
    ids = {v for _, v in choices}
    return (gr.update(choices=choices, value=[v for v in (sel or []) if v in ids]), choices,
            batch_runner.summary_html(), note)


# ── ④ 결과 파일 다시 교정 · 의심 목록─────────────────────────────────────────

def _suspect_books() -> list[str]:
    d = RESULTS_DIR / typo_suspects.SUBDIR
    files = sorted(d.glob("*.tsv"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []
    return [p.stem for p in files]


def _reclean_views():
    books = _suspect_books()
    return (gr.update(choices=[p.name for p in reclean.list_results(RESULTS_DIR)], value=[]),
            gr.update(choices=books, value=books[0] if books else None))


def _reclean_run(names):
    if not names:
        yield "<div class='note info'>다시 교정할 파일을 먼저 고르세요.</div>", gr.update()
        return
    done = []
    for i, name in enumerate(names, 1):
        yield (f"<div class='note info'>다시 교정 중 {i}/{len(names)} — {html.escape(name)}</div>",
               gr.update())
        done += reclean.reclean_files([RESULTS_DIR / name])
    lines = []
    for r in done:
        if r["skipped"]:
            lines.append(f"<li>{html.escape(r['path'].name)} — 건너뜀: {html.escape(r['skipped'])}</li>")
        else:
            what = (f"오타 {r['typos']}곳·띄어쓰기 {r['spaces']}곳 교정" if r["changed"] else "바뀐 곳 없음")
            lines.append(f"<li>{html.escape(r['path'].name)} — {what} · 의심 {r['n_suspects']}곳</li>")
    backups = {str(r["backup"].parent) for r in done if r["backup"]}
    tail = f"<div>원본 보관: {html.escape(', '.join(backups))}</div>" if backups else ""
    books = _suspect_books()
    last = next((r["path"].stem for r in reversed(done) if r["suspects"]), None)
    yield (f"<div class='note ok'>다시 교정 완료 {len(done)}개<ul>{''.join(lines)}</ul>{tail}</div>",
           gr.update(choices=books, value=last or (books[0] if books else None)))


def _remake_choices() -> list[tuple[str, str]]:
    """NotebookLM용 다시 만들기 목록 — (화면 표시, 파일 이름). 정제 안 한 쪽 단위 결과는 뺀다."""
    return [(r["path"].name + ("" if r["raw"] else " — 쪽 표지 없음(원문 사본 없음)"), r["path"].name)
            for r in remake_md.list_targets(RESULTS_DIR) if not r["skip"]]


def _remake_run(names):
    if not names:
        yield "<div class='note info'>다시 만들 결과를 먼저 고르세요.</div>"
        return
    backup = remake_md.BACKUP_ROOT / f"재변환_{time.strftime('%Y%m%d_%H%M%S')}"
    lines = []
    for i, name in enumerate(names, 1):
        yield f"<div class='note info'>다시 만드는 중 {i}/{len(names)} — {html.escape(name)}</div>"
        try:
            r = remake_md.remake(RESULTS_DIR / name, backup)
        except Exception as e:   # 한 권 실패로 나머지를 멈추지 않는다 — 원본은 바꾸기 전에 _백업 에 있다
            lines.append(f"<li>{html.escape(name)} — ⚠ 실패: {html.escape(f'{type(e).__name__}: {e}')}</li>")
            continue
        what = f"쪽 표지 {r['marks']}개" if r["raw"] else "쪽 표지 없음(원문 사본 없음)"
        extra = "".join(f" · {html.escape(l.strip())}" for l in r["logs"] if "나눔" in l)
        lines.append(f"<li>{html.escape(name)} — {html.escape(r['status'])} · {what} · "
                     f"{html.escape(r['toc'])}{extra}</li>")
    yield (f"<div class='note ok'>다시 만들기 {len(names)}개<ul>{''.join(lines)}</ul>"
           f"<div>원본 보관: {html.escape(str(backup))}</div></div>")


# ── 표·도식 보강 (intent 2026-12-12) — 표·도식이 있는 쪽만 Antigravity(구독)로 다시 받아 그 쪽을 바꿔 넣는다.
# 따로 도는 프로그램(tools/agy_enrich.py)이 하고, 화면은 시작·멈춤을 시키고 진행을 보여 준다(2026-12-19 일원화) ──

_ENRICH_COUNT_MAX = 20      # 이만큼 고를 때까지만 보낼 쪽을 미리 센다 — 책마다 쪽 원문 파일을 열어 수백 권이면 몇 분 걸린다


def _ask_dir(title: str, current: str) -> str:
    """이 PC에서 도는 로컬 서버라 Windows 폴더 선택 창을 서버 쪽에서 띄운다. 취소하면 지금 값 그대로."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)   # 브라우저 뒤에 숨지 않게
    chosen = filedialog.askdirectory(parent=root, title=title,
                                     initialdir=current if current and Path(current).is_dir() else None)
    root.destroy()
    return str(Path(chosen)) if chosen else current


def _enrich_dir(folder) -> Path:
    return Path(str(folder or "").strip().strip('"') or RESULTS_DIR)


def _enrich_choices(folder=None) -> list[str]:
    """그 폴더의 결과 가운데 보강할 수 있는 책(쪽 원문 파일이 있는 .md)."""
    return [p.name for p in sorted(_enrich_dir(folder).glob("*.md")) if storage_manager.page_file_path(p).exists()]


def _enrich_list_update(folder):
    folder = _enrich_dir(folder)
    if not folder.is_dir():
        return gr.update(choices=[], value=[]), f"<div class='note info'>{html.escape(str(folder))} 폴더가 없습니다.</div>"
    names = _enrich_choices(folder)
    return (gr.update(choices=names, value=[]),
            f"<div>보강할 수 있는 책 {len(names)}권 — 고르지 않고 실행하면 전부 합니다(받아 둔 쪽은 건너뜁니다).</div>")


def _enrich_set_dir(folder):
    """대상 폴더를 바꾸면 이 PC 설정에 남긴다 — 다음에 열어도 그 폴더다. 기본(02_결과)이면 빈 값으로."""
    folder = (folder or "").strip().strip('"')
    same = not folder or Path(folder).resolve() == RESULTS_DIR.resolve()
    config.save({"enrich_dir": "" if same else folder})
    return folder or str(RESULTS_DIR), *_enrich_list_update(folder)


def _enrich_set_out(folder):
    folder = (folder or "").strip().strip('"')
    config.save({"enrich_out_dir": folder})
    return folder


def _enrich_count(folder, names):
    if not names:
        return _enrich_list_update(folder)[1]
    if len(names) > _ENRICH_COUNT_MAX:
        return f"<div>{len(names)}권을 골랐습니다 — 보낼 쪽은 실행하면서 책마다 셉니다.</div>"
    folder, lines, total = _enrich_dir(folder), [], 0
    agy_enrich.set_cache([folder / n for n in names])
    for name in names:
        p = figure_enrich.plan(folder / name)
        total += 0 if p["skip"] else p["to_send"]
        lines.append(f"<li>{html.escape(name)} — " + (f"건너뜀: {html.escape(p['skip'])}" if p["skip"] else
                     f"표·도식 쪽 {p['targets']}쪽 · 보낼 쪽 {p['to_send']}쪽") + "</li>")
    return (f"<div class='note info'>책 {len(names)}권 · {total}쪽의 쪽 그림(본문 포함)과 읽은 글자를 "
            f"Antigravity(구글)로 보냅니다.<ul>{''.join(lines)}</ul></div>")


def _enrich_unenriched(folder=None) -> list[str]:
    """'보강 안 한 것 모두 선택' — 받아 둔 보관분이 없는 결과, 그리고 보관분이 있어도 중간에 멈춰 보낼 쪽이 남은
    결과(Gemini 검토 2026-12-13). 쪽 세기는 보관분이 있는 책만 한다(로컬, 빠름)."""
    folder, out = _enrich_dir(folder), []
    names = _enrich_choices(folder)
    agy_enrich.set_cache([folder / n for n in names])
    for n in names:
        if figure_enrich.cache_path(folder / n).exists():
            p = figure_enrich.plan(folder / n)
            if p["skip"] or not p["to_send"]:
                continue
        out.append(n)
    return out


def _enrich_view(msg: str = ""):
    """→ (진행 표, 실행·일시 멈춤·이어서 하기·중지 버튼) — 지금 단계에서 되는 버튼만 켠다."""
    ph = agy_enrich.phase()
    busy = ph in ("run", "pausing", "paused", "stopping")
    note = (f"<div class='note info'>{html.escape(msg)}</div>" if msg else "") + agy_enrich.status_text()
    return (note, *(gr.update(interactive=on) for on in
                    (not busy, ph == "run", ph in ("pausing", "paused", "stopped"), ph in ("run", "pausing", "paused"))))


def _enrich_start(folder, names, out, model):
    folder, out = _enrich_dir(folder), (out or "").strip().strip('"')
    if out and not Path(out).is_absolute():
        return _enrich_view("저장 폴더는 전체 경로로 적어 주세요(예: D:/결과) — 「폴더 선택…」을 쓰면 편합니다.")
    config.save({"enrich_model": model, "enrich_out_dir": out})
    return _enrich_view(agy_enrich.launch([str(folder / n) for n in names] if names else [str(folder)],
                                          model=model, out=out))


def _enrich_alive() -> bool:
    """① 처리 끝에 이은 앞 보강이 아직 쪽을 받는 중인가 — 그 사이 새로 시작하면 멈춤 표시가 풀려 앞 실행이 끝까지 보낸다."""
    return any(t.name == "figure-enrich" and t.is_alive() for t in threading.enumerate())


def _suspect_rows(book):
    if not book:
        return [], "<div class='note info'>의심 목록이 아직 없습니다. 일괄 처리나 다시 교정을 하면 생깁니다.</div>"
    known = user_typos.load()
    rows = [r for r in typo_suspects.read(RESULTS_DIR / typo_suspects.SUBDIR / f"{book}.tsv")
            if r["wrong"] not in known]
    if not rows:
        return [], "<div class='note info'>이 책에는 확인할 의심 단어가 없습니다.</div>"
    return ([[False, r["wrong"], r["suggestion"], r["count"], r["context"]] for r in rows],
            f"<div>의심 {len(rows)}곳 — '바뀔 곳'은 등록하면 이 책에서 바뀌는 곳의 수입니다.</div>")


def _suspect_register(book, table):
    picked = [(str(r[1]), str(r[2])) for r in (table or [])
              if r and r[0] in (True, 1, "true", "True")]
    if not picked:
        rows, _ = _suspect_rows(book)
        return rows, "<div class='note info'>등록할 항목의 '등록' 칸을 먼저 체크하세요.</div>"
    src = next((p for p in (RESULTS_DIR / f"{book}.md", RESULTS_DIR / f"{book}.txt") if p.exists()), None)
    added, rejected = user_typos.add(picked, text=src.read_text(encoding="utf-8") if src else None)
    rows, _ = _suspect_rows(book)
    msg = f"{added}개 등록했습니다. '결과 파일 다시 교정'을 누르면 이 책에도 반영됩니다."
    if rejected:
        msg += "<ul>" + "".join(f"<li>{html.escape(w)} → {html.escape(r)}: {html.escape(why)}</li>"
                                for w, r, why in rejected) + "</ul>"
    return rows, f"<div class='note {'ok' if added else 'info'}'>{msg}</div>"


def _progress_html(pages_done: int, total: int, label: str,
                   elapsed_str: str = "", done: bool = False,
                   unit: str = "페이지") -> str:
    pct = int(pages_done / total * 100) if total > 0 else 0
    fill_cls = "prog-fill done" if done else "prog-fill"
    idle = " prog-idle" if (pages_done == 0 and not done) else ""
    step_text = f"{pages_done}/{total} {unit} · {pct}%" if total > 0 else ""
    elapsed_html = f'<span class="muted">경과 {elapsed_str}</span>' if elapsed_str else ""
    return f"""
<div class="prog{idle}">
  <div class="prog-top"><span>{label}{elapsed_html}</span><span class="prog-num">{step_text}</span></div>
  <div class="prog-track"><div class="{fill_cls}" style="width:{pct}%"></div></div>
</div>"""


# 정제 후 한글이 원문의 이 비율 밑이면 정제본을 버린다(분량 급감). 실측(2026-10-19, 보관 원문 73권):
# 보존율 최소 0.955(중앙 0.998), 부속물 제거를 켜면 최소 0.843(중앙 0.986)
_SHRINK_LIMIT = 0.85
_SHRINK_LIMIT_FRONT = 0.70


def _shrink_guard(src_pages: list[str], cleaned: str | None, logs: list[str],
                  front_matter: bool = False) -> str | None:
    """내장 규칙 정제가 본문을 크게 지웠으면 정제본을 버리고(None → 정제 없이 저장) 경고를 남긴다.
    LLM 정제에는 분량 가드가 있지만 내장 규칙에는 없어, 규칙 회귀로 본문이 지워져도 '완료'였다."""
    if not cleaned:
        return cleaned
    src = sum(len(re.findall(r"[가-힣]", p)) for p in src_pages)
    out = len(re.findall(r"[가-힣]", cleaned))
    if src >= 200 and out < src * (_SHRINK_LIMIT_FRONT if front_matter else _SHRINK_LIMIT):
        logs.append(f"  ⚠️ 문장 정제 미적용 — 정제 후 한글이 {100 - out * 100 // src}% 줄어(분량 급감) "
                    "정제 전 원문으로 저장")
        return None
    return cleaned


def _clean_degrade_note(crep: dict | None) -> str:
    """정제가 원문으로 강등된 구간 안내. 없으면 ''.

    2026-10-13: 키가 401 로 거절돼 결과물 4건 모두 정제가 안 됐는데 '완료'로만 보여 알 수 없었다 —
    처리 로그·② 대기열·④ 처리 기록에 같은 문구로 남긴다.
    """
    if not crep or not (crep["fallback_api"] or crep["fallback_guard"]):
        return ""
    why = []
    if crep["fallback_api"]:
        why.append(f"API 오류 {crep['fallback_api']} — 키·연결 확인")
    if crep["fallback_guard"]:
        why.append(f"응답 부족 {crep['fallback_guard']}")
    n = crep["fallback_api"] + crep["fallback_guard"]
    return f"문장 정제 미적용 {n}/{crep['chunks']} 구간({', '.join(why)}) — 그 구간은 원문 그대로 저장"


def _status_text(page_num: int, total: int, pct: int,
                 logs: list[str], elapsed_str: str = "") -> str:
    header = f"처리 중: {page_num}/{total} 페이지 ({pct}%)"
    if elapsed_str:
        header += f"  |  경과: {elapsed_str}"
    # ① 탭 처리는 브라우저 연결에 묶여 있다 — 닫거나 새로고침하면 Gradio 가 처리를 끝낸다(② 일괄은 계속)
    lines = [header, "  ※ 처리가 끝날 때까지 이 브라우저 탭을 닫거나 새로고침하지 마세요(멈춥니다)."
                     " 오래 걸리는 책은 ② 일괄 처리를 쓰면 탭을 닫아도 계속됩니다."]
    if logs:
        lines.append("")
        lines.extend(logs[-5:])
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# 공통: 페이지 계획 (지연 렌더링)
# ══════════════════════════════════════════════════════════════════════════════

def _page_plan(file_path: Path, start_page: int = 1, max_pages: int | None = None,
               notes: list[str] | None = None):
    """
    (총페이지수, 이터레이터[(page_num, image)]) 반환.

    대용량(책 스캔) 대응: PDF는 전 페이지를 한꺼번에 메모리에 올리지 않고
    `pdf_splitter.iter_pdf_pages`로 batch 단위 지연 렌더링한다. DPI는 config의
    default_dpi(기본 200)를 따른다 → 네트워크 전송량·메모리 동시 감소.

    PDF(이 경로는 텍스트 레이어 없는 스캔본)는 먼저 본문 쪽에서 머리글·바닥글 여백을 재고
    (margin_detector), 모든 쪽의 그 띠를 흰색으로 가린 뒤 넘긴다. 측정 결과는 notes 에 적는다.
    """
    dpi = config.get_default_dpi()
    fmt_type = detector.detect(file_path)

    if fmt_type == "pdf":
        total = pdf_splitter.count_pages(file_path)
        last = total if max_pages is None else min(total, start_page + max_pages - 1)

        margins = None
        if config.get_auto_margin():
            try:
                margins = margin_detector.measure(file_path, total)
            except Exception as e:      # 측정 실패는 여백 그대로 처리 — 파일 전체를 막지 않는다
                if notes is not None:
                    notes.append(f"  ⚠ 여백 자동 측정 실패 → 여백 그대로 인식 ({e})")
            if notes is not None and margins is not None:
                notes.append(f"  📐 {margins.describe()}")
            if margins is not None and not margins.active:
                margins = None

        def _gen():
            k = 0
            for img in pdf_splitter.iter_pdf_pages(
                file_path, dpi=dpi, first_page=start_page, last_page=last
            ):
                n = start_page + k
                yield n, (margin_detector.apply(img, margins, n) if margins else img)
                k += 1

        return total, _gen()

    # 단일 이미지 파일
    imgs = pdf_splitter.load_image(file_path)
    total = len(imgs)
    end = total if max_pages is None else min(total, start_page - 1 + max_pages)

    def _gen_img():
        for idx in range(start_page - 1, end):
            yield idx + 1, imgs[idx]

    return total, _gen_img()


# 복구본 쪽 끝에 붙이는 그림·표 자리표시 한 줄(JSON) — 본문엔 표 자리 표지만 있어, 이게 없으면
# 이어 붙인 쪽의 표가 통째로 사라졌다(분석의힘 표 8개, 2026-11-02)
_CKPT_FIG = "⟦그림·표⟧ "


# 쪽 교정을 미룬 쪽(1차는 판독 원문만 남긴다 — intent 2026-11-10)의 표지 줄(JSON): 판독 원문 그대로·엔진·신뢰도·
# 검토 표시. 이 줄이 없는 쪽은 옛 복구본 — 본문이 이미 교정된 글이라 다시 교정하지 않는다
_CKPT_RAW = "⟦판독 원문⟧ "


def _ckpt_chunk(p: PageResult) -> str:
    """OCR 복구본에 적는 쪽 하나 — '[페이지 N]' + 본문 (+ 그림·표 자리표시 줄) (+ 판독 원문 표지 줄)."""
    raw = bool(p.raw_text) and not p.corrected_text
    chunk = f"[페이지 {p.page_num}]\n{p.raw_text if raw else p.corrected_text}"
    if p.figures:
        chunk += "\n" + _CKPT_FIG + json.dumps(p.figures, ensure_ascii=False)
    if raw:
        chunk += "\n" + _CKPT_RAW + json.dumps(
            {"raw_text": p.raw_text, "engine": p.engine.value, "confidence": p.confidence,
             "needs_review": p.needs_review, "review_reason": p.review_reason, "heads": p.heads}, ensure_ascii=False)
    return chunk


def _resume_pages(stem: str) -> tuple[list[PageResult], Path | None]:
    """앞 실행이 끊겨 남긴 OCR 복구본(02_결과/{stem}_OCR중*.txt)에서 1쪽부터 이어진 쪽을 되살린다.
    → (복원 쪽, 쓴 복구본). 복구본이 여럿이면 쪽이 가장 많은 것. 마지막 쪽은 기록 도중 끊겼을 수
    있어 버리고 다시 읽는다. 본문·그림표 자리표시만 남아 있어 엔진은 RESTORED, 빈 본문은 빈 페이지로.
    표 내용이 없는 쪽(그림·표 줄을 적기 전의 복구본)에서 멈춘다 — 그 쪽부터 다시 읽는다."""
    best: list[tuple[int, str]] = []
    src = None
    for f in sorted(RESULTS_DIR.glob(f"{glob.escape(stem)}_OCR중*.txt")):
        if f in _CleanCheckpoint.live:
            continue
        try:
            pages = remake_md.read_raw_pages(f)[0]
        except (OSError, UnicodeDecodeError):
            continue
        # 미리보기 뒤 '계속'(4쪽부터)처럼 1쪽부터가 아닌 복구본은 이어 붙일 수 없다
        if [n for n, _ in pages] == list(range(1, len(pages) + 1)) and len(pages) > len(best):
            best, src = pages, f
    restored: list[PageResult] = []
    for n, body in best[:-1]:
        lines = body.split("\n")
        figs = [json.loads(ln[len(_CKPT_FIG):]) for ln in lines if ln.startswith(_CKPT_FIG)]
        raw = [json.loads(ln[len(_CKPT_RAW):]) for ln in lines if ln.startswith(_CKPT_RAW)]
        t = "\n".join(ln for ln in lines if not ln.startswith((_CKPT_FIG, _CKPT_RAW))).strip()
        if raw:     # 교정을 미룬 쪽 — 판독 원문 그대로 되살린다(쪽 교정은 다 읽은 뒤 _correct_pages 가 한다)
            t = raw[0]["raw_text"]
            p = PageResult(page_num=n, raw_text=t, corrected_text="", engine=OCREngine(raw[0]["engine"]),
                           confidence=raw[0]["confidence"], figures=figs[0] if figs else [],
                           needs_review=raw[0]["needs_review"], review_reason=raw[0]["review_reason"],
                           heads=raw[0].get("heads"))
        else:
            p = PageResult(page_num=n, raw_text=t, corrected_text=t, engine=OCREngine.RESTORED,
                           confidence=0.0, figures=figs[0] if figs else [],
                           is_blank=not t, blank_reason="복원(빈 쪽)" if not t else "")
        if not set(figure_detector.TABLE_TOKEN_RE.findall(t)) <= {
                figure_detector.TABLE_TOKEN_RE.match(k).groups() for k in writer._page_tables(p)}:
            break
        restored.append(p)
    return (restored, src) if restored else ([], None)


def _failed_page(page_num: int, reason: str) -> tuple[PageResult, list[str]]:
    """읽지 못한 쪽 — 비워 두고 검토 필요로 남긴다(파일 전체는 계속)."""
    return (PageResult(page_num=page_num, raw_text="", corrected_text="",
                       engine=OCREngine.RAPIDOCR, confidence=0.0,
                       needs_review=True, review_reason=reason),
            [f"  p.{page_num}: ⚠ {reason} — 이 쪽은 비워 두고 계속"])


# ══════════════════════════════════════════════════════════════════════════════
# 단일 페이지 OCR
# ══════════════════════════════════════════════════════════════════════════════

# 비용 우선 모드에서 한 문서의 Vision 폴백 쪽 수 상한 — CLI(ocr_tool)와 같은 클래스
_VisionBudget = claude_vision.VisionBudget


def _process_page(image, page_num: int, lang: str,
                  no_preprocess: bool, no_fallback: bool, no_figure: bool,
                  llm_correct: bool, llm_budget: int,
                  quick: bool = False,
                  vision_first: bool = False,
                  vision_budget: _VisionBudget | None = None,
                  correct: bool = True) -> tuple[PageResult, list[str]]:
    """
    correct=False : 쪽 교정을 미룬다 — 판독 원문만 담아 돌려주고, 교정은 다 읽은 뒤 _correct_pages 가 한다
      (전체 처리 _run_ocr. intent 2026-11-10 정제-후처리-통합)

    vision_first=True : Vision 우선 모드 (API 키 있을 때)
      1순위: Vision 엔진     — 레이아웃 이해, 마진 무시, 한국어 고정확도
      2순위: RapidOCR 한글 v5 — Vision 실패/미설정 시 자동 전환

    vision_first=False (기본): RapidOCR 우선 모드 (비용 우선)
      1순위: RapidOCR 한글 v5 — 로컬·무료·빠름
      2순위: Vision 엔진     — 저신뢰도·자모분리 시 폴백

    quick=True : 미리보기 전용 경량 모드
    """
    logs: list[str] = []
    placeholders: list[str] = []

    # ══════════════════════════════════════════════════════════════════════════
    # 0단계: 빈 페이지 감지 (OCR 전 차단 — API 크레딧 절약)
    # Vision 우선 모드에서는 fast 모드(픽셀·엣지만, OCR 생략)로 실행 —
    # 어차피 Vision 이 본문을 읽으므로 로컬 OCR 로 빈 쪽을 확정할 필요가 없다.
    # ══════════════════════════════════════════════════════════════════════════
    blank = blank_detector.check(image, fast=(quick or vision_first))
    if blank.is_blank:
        logs.append(
            f"  p.{page_num}: ⬜ 빈 페이지 감지 [{blank.reason}] → 건너뜀"
        )
        return PageResult(
            page_num=page_num,
            raw_text="",
            corrected_text="",
            engine=OCREngine.RAPIDOCR,
            confidence=0.0,
            is_blank=True,
            blank_reason=blank.reason,
        ), logs

    # ══════════════════════════════════════════════════════════════════════════
    # Vision 우선 모드 (API 키 있을 때)
    # ══════════════════════════════════════════════════════════════════════════
    vision_first_err = ""
    if vision_first and claude_vision.is_available():
        logs.append(f"  p.{page_num}: {claude_vision.provider_label()} 처리 중...")
        try:
            _t = time.time()
            ocr_result = claude_vision.run(image, lang_hint=lang)
            logs.append(f"  p.{page_num}: ✅ Vision 완료 ({time.time() - _t:.1f}s)")
            return _finalize(ocr_result, page_num, placeholders, llm_correct, llm_budget, correct=correct), logs
        except Exception as e:
            logs.append(f"  p.{page_num}: Vision 오류 {time.time() - _t:.1f}s → {LOCAL_OCR_NAME} 폴백 ({e})")
            # Vision 실패 시 RapidOCR 로 전환 — 그 쪽은 검토 필요로 남긴다(아래)
            vision_first_err = str(e)

    elif vision_first and not claude_vision.is_available():
        logs.append(f"  p.{page_num}: ⚠ API 키 미설정 → {LOCAL_OCR_NAME}(으)로 처리")

    # ══════════════════════════════════════════════════════════════════════════
    # RapidOCR 처리 (우선 or Vision 실패 폴백)
    # ══════════════════════════════════════════════════════════════════════════
    report    = quality_diagnoser.diagnose(image)
    ocr_image = image

    # 그림·표 감지 (Vision 우선 모드·빠른 모드에서는 생략)
    anchors: list[tuple[float, str]] = []   # 표 자리(쪽 높이 비율, 표지) — 본문 그 자리에 표를 넣는다
    if not no_figure and not quick and not vision_first:
        det = figure_detector.detect(image, lang=lang)
        if det.regions:
            placeholders = [figure_detector.build_placeholder(r) for r in det.regions]
            anchors = [(r.y / image.height, figure_detector.table_token(page_num, r.index))
                       for r in det.regions if r.kind == "table" and r.table_md]
            ocr_image = det.masked_image or image
            logs.append(f"  p.{page_num} 감지 영역: {len(det.regions)}개")
        ids, got = _object_ids(image, page_num, logs)      # 표·도식 자리에 빈 식별자 — 보강이 그 자리만 채운다
        placeholders, anchors = placeholders + ids, anchors + got

    # 이미지 품질 진단만으로는 Vision 에 보내지 않는다 — RapidOCR 을 먼저 돌리고 신뢰도로 판단한다.
    # 실측(2026-10-15, B2B영업전략 301쪽): 품질불량 진단 35쪽 중 34쪽을 RapidOCR 이 원문과
    # 99~100% 일치하게 읽었다(신뢰도 92+). 진단은 전처리 강도(report)에만 쓴다.
    # Vision 엔진은 실패 시 예외를 던진다 — 받지 않으면 한 쪽 실패로 파일 전체가 중단된다
    vision_err = ""
    over_budget = False   # 문서당 Vision 상한 소진 — 유료 호출 없이 로컬 결과로 남긴다
    def _budget_ok() -> bool:
        nonlocal over_budget
        if vision_budget is None or vision_budget.take():
            return True
        over_budget = True
        return False

    # 전처리
    if no_preprocess:
        processed = ocr_image
    elif quick:
        processed = preprocessor.quick_preprocess(ocr_image)
    else:
        # 딥러닝 피처(RGB 컬러/그라데이션) 보존 경량 전처리
        processed = preprocessor.preprocess_for_rapidocr(ocr_image, report)

    # RapidOCR 이 실패하면 신뢰도 0 결과가 와서 아래 저신뢰 흐름(Vision 폴백·검토 필요)을 탄다
    # 한글 교정기는 _finalize 에서 1번만 — 두 번 돌리면 띄어쓰기를 다시 붙이기도 한다
    ocr_result  = rapidocr_engine.smart_run(processed, default_lang=lang, fast=quick, refine=False, lift_blocks=True,
                                            anchors=anchors)
    low_quality = ocr_result.confidence < config.get_confidence_threshold() or ocr_result.has_jamo_split

    # RapidOCR 저신뢰도 → Vision 폴백(비용 우선 모드·일괄 아닐 때만), 못 하면 검토 필요로 남긴다
    if low_quality:
        # 문서당 상한 넘으면 호출 안 함
        if not vision_first and not no_fallback and claude_vision.is_available() and _budget_ok():
            reason = "자모분리" if ocr_result.has_jamo_split else f"신뢰도 {ocr_result.confidence:.1f}%"
            logs.append(f"  p.{page_num}: {reason} → {claude_vision.provider_label()} 폴백")
            try:
                vision_result = claude_vision.run(image, lang_hint=lang)
            except Exception as e:
                vision_err = str(e)
                logs.append(f"  p.{page_num}: 폴백 실패 → 로컬 OCR 결과 유지 ({e})")
            else:
                return _finalize(vision_result, page_num, placeholders, llm_correct, llm_budget, correct=correct), logs
        reason = ("자모 분리 감지" if ocr_result.has_jamo_split
                  else f"신뢰도 낮음 ({ocr_result.confidence:.1f}%)")
        if vision_err:
            reason += " · Vision 폴백 실패"
        elif over_budget:
            reason += " · 문서당 Vision 상한 도달(비용 보호)"
        if vision_first_err:
            reason += " · Vision 오류"
        logs.append(f"  p.{page_num}: ⚠ {reason} — 검토 필요")
        return _finalize(ocr_result, page_num, placeholders, llm_correct, llm_budget,
                         needs_review=True, review_reason=reason, correct=correct), logs
    if vision_first_err:
        reason = f"Vision 오류 → {LOCAL_OCR_NAME} 결과 ({vision_first_err[:80]})"
        logs.append(f"  p.{page_num}: ⚠ {reason} — 검토 필요")
        return _finalize(ocr_result, page_num, placeholders, llm_correct, llm_budget,
                         needs_review=True, review_reason=reason, correct=correct), logs

    logs.append(f"  p.{page_num}: {LOCAL_OCR_NAME} 신뢰도 {ocr_result.confidence:.1f}%")
    return _finalize(ocr_result, page_num, placeholders, llm_correct, llm_budget, correct=correct), logs


def _object_ids(image, page_num: int, logs: list[str]) -> tuple[list[str], list[tuple[float, str]]]:
    """배치 감지로 찾은 표·도식 → (자리표시, 본문에 끼울 표지). 표 자리 표지의 길을 그대로 쓰고 번호만 100 을 더한다."""
    if not layout_detect.available():
        return [], []
    try:
        found = layout_detect.objects(image)
    except Exception as e:      # 식별자를 못 남겨도 글자 읽기는 계속한다(보강은 위아래 글로 자리를 찾는다)
        logs.append(f"  p.{page_num}: ⚠ 표·도식 자리 감지 실패 — {type(e).__name__}: {e}")
        return [], []
    return ([f"[표 {100 + k}]\n{object_place.empty(f'{o['kind']} p{page_num}-{k}')}" for k, o in enumerate(found, 1)],
            [(o["box"][1], figure_detector.table_token(page_num, 100 + k)) for k, o in enumerate(found, 1)])


def _side_blocks(ocr_result, page_num: int) -> tuple[str, list[str]]:
    """본문과 따로 놓인 글(R-24) → (쪽 번호를 넣은 본문, 자리표시). 표 자리 표지의 길을 그대로 쓴다.
    표지 안의 글은 책 단위 정제를 거치지 않으므로 여기서 교정·띄어쓰기를 마친다."""
    def fix(t: str) -> str:
        t = hanja_gloss.drop_stray(t, ocr_result.text + t)
        t = hanja_gloss.tidy(_correct_text(t, ocr_result.engine.value, False, 0))[0]
        for f in (spacing.fix_spacing, punct_spacing.fix_punct_spacing, number_spacing.fix_number_spacing):
            t = f(t)[0]
        return " ".join(t.split())
    text, out = ocr_result.text, []
    for k, (kind, paras) in enumerate(getattr(ocr_result, "side_blocks", None) or []):
        no = side_blocks.FIRST_NO + k
        text = text.replace(figure_detector.table_token(0, no), figure_detector.table_token(page_num, no))
        done = [fix(p) or p for p in paras]              # 교정이 글을 통째로 지우면 읽은 그대로
        out.append(f"[표 {no}]\n{side_blocks.render(kind, done)}")
    return text, out


def _finalize(ocr_result, page_num: int, placeholders: list[str],
              llm_correct: bool, llm_budget: int,
              needs_review: bool = False, review_reason: str = "", correct: bool = True) -> PageResult:
    """
    OCR 결과 → 최종 텍스트 변환 (엔진별 전체 처리 체인 적용).

    처리 순서:
      1. L1  — char_normalizer  (Unicode·합자·특수기호·한글분절·영문혼동)
      2. L2  — spellcheck       (한국어 맞춤법, 설치 시 자동)
      3. 후처리 — postprocessor.process_full()
              RapidOCR: 쪽번호·마진노이즈제거 → 단락복원 → 공백정규화
              Vision:   단락복원 → 공백정규화
      4. L3  — llm_corrector    (Claude Haiku 문맥 교정, 활성화 시)

    correct=False 면 판독 원문만 담는다(교정본은 빈 글) — 교정은 다 읽은 뒤 _correct_pages 가 같은 체인으로 한다.
    """
    text, blocks = _side_blocks(ocr_result, page_num)
    placeholders = [f for f in placeholders if not side_blocks.is_block(f)] + blocks
    page = PageResult(
        page_num=page_num, raw_text=text, corrected_text="",
        engine=ocr_result.engine, confidence=ocr_result.confidence,
        figures=placeholders, needs_review=needs_review, review_reason=review_reason,
        heads=getattr(ocr_result, "heads", None),
    )
    if correct:
        # 표 자리 표지(⟨TABLE:쪽-번호⟩)는 교정·줄 잇기에 넣지 않는다 — 표지 사이 본문 조각만 교정하고 다시 잇는다
        page.corrected_text = _recorrect(text, page, llm_correct, llm_budget)
    return page


def _correct_text(text: str, engine_str: str, llm_correct: bool, llm_budget: int) -> str:
    """_finalize 의 엔진별 교정 체인 — engine_str: 'rapidocr' 또는 Vision 엔진('gemini'·'claude_vision'·'ollama')"""
    if not text.strip():
        return ""

    # L1 — 규칙 기반 보정 (합자·특수기호·한글분절·영문혼동)
    text = char_normalizer.normalize_all(text)

    # MyOCR 기반 한국어 정제 (띄어쓰기, 맞춤법, 어절 쪼개짐/결합 보정)
    try:
        from core.korean_corrector import refine_korean_text
        text = refine_korean_text(text)
    except Exception:
        pass
    text, _ = user_typos.apply(text)   # ④ 의심 목록에서 사람이 등록한 오타

    # L2 — 한국어 맞춤법 검사 (설치된 경우)
    if spellcheck.is_available():
        text = spellcheck.correct_safe(text)

    # 후처리 — 엔진별 분기
    text = postprocessor.process_full(text, engine=engine_str)

    # L3 — LLM 문맥 교정 (활성화 시)
    if llm_correct and llm_corrector.is_available():
        text = llm_corrector.correct(text, budget=llm_budget)
    return text


# ══════════════════════════════════════════════════════════════════════════════
# 디지털 PDF 텍스트 레이어 직접 추출 (OCR·Vision API 미사용)
# ══════════════════════════════════════════════════════════════════════════════

def _finalize_digital(text: str, page_num: int) -> PageResult:
    """디지털 PDF 텍스트 레이어 1페이지 → PageResult (OCR·Vision·API 없음).

    내장 텍스트는 이미 유니코드 정상이라 OCR 교정(char_normalizer)·마진 노이즈
    제거가 불필요하다. 다단 편집의 컬럼 줄바꿈만 문단으로 복원하고 공백을
    정규화한다(Vision과 동일한 경량 후처리). 텍스트가 거의 없는 페이지(빈 페이지·
    이미지 전용)는 blank 처리해 저장·정제 대상에서 제외한다.
    """
    raw = text or ""
    if pdf_text_layer.real_chars(raw) < pdf_text_layer.MIN_PAGE_CHARS:
        return PageResult(
            page_num=page_num, raw_text="", corrected_text="",
            engine=OCREngine.PDF_TEXT, confidence=100.0,
            is_blank=True, blank_reason="텍스트 없음(빈 페이지·이미지 전용)",
        )
    corrected = postprocessor.process_full(raw, engine=OCREngine.PDF_TEXT.value)
    return PageResult(
        page_num=page_num, raw_text=raw, corrected_text=corrected,
        engine=OCREngine.PDF_TEXT, confidence=100.0,
    )


def _finalize_text(text: str, page_num: int) -> PageResult:
    """txt 1쪽 → PageResult. 이미 읽어 정리된 본문이라 후처리 없이 그대로 쓴다."""
    return PageResult(page_num=page_num, raw_text=text, corrected_text=text,
                      engine=OCREngine.PDF_TEXT, confidence=100.0)


def _read_txt(path: Path) -> str:
    """txt 입력을 읽는다 — UTF-8 만 받아 메모장의 ANSI(cp949)·유니코드(UTF-16) 저장본이 '실패'였다."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")


def _text_pages(text: str, size: int = 2000) -> list[str]:
    """txt 본문을 문단 경계에서 약 size자씩 묶어 '쪽'으로 나눈다.

    정제기는 쪽을 쪼개지 않고 구간으로 묶으므로, 책 전체를 한 쪽으로 넘기면 구간이 하나가 된다.
    """
    pages: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for para in (p.strip("\n") for p in text.replace("\r\n", "\n").split("\n\n")):
        if not para.strip():
            continue
        if cur and cur_len + len(para) > size:
            pages.append("\n\n".join(cur))
            cur, cur_len = [], 0
        cur.append(para)
        cur_len += len(para)
    if cur:
        pages.append("\n\n".join(cur))
    return pages


def _page_reader(file_path: Path, lang: str, no_preprocess: bool, no_fallback: bool,
                 no_figure: bool, llm_correct: bool, llm_budget: int, vision_first: bool):
    """쪽 번호 → (PageResult, 로그). 디지털 PDF에서 내장 글자가 깨진 쪽만 이미지로 다시 읽는다."""
    def read(page_num: int):
        image = next(pdf_splitter.iter_pdf_pages(
            file_path, dpi=config.get_default_dpi(), first_page=page_num, last_page=page_num))
        return _process_page(image, page_num, lang, no_preprocess, no_fallback, no_figure,
                             llm_correct, llm_budget, vision_first=vision_first)
    return read


def _run_digital_pdf(file_path: Path, pages_text: list[str], out_fmt: OutputFormat,
                     cleanup: bool, front_matter: bool, start_time: float,
                     label: str = "디지털 PDF 추출",
                     garbled_pages=(), read_page=None, noisy_pages=(), repaired_lines=None,
                     page_fn=_finalize_digital, local_clean: bool = True, md_pair: bool = False):
    """디지털 PDF(텍스트 레이어 보유) 전용 초고속 경로.

    local_clean=True(기본): 문장 정제를 내장 규칙(설정 시 로컬 exaone3.5)으로 — 유료 API 로 보내지 않는다.
    디지털 PDF·txt 는 읽는 방식과 상관없이 이 경로다 — 글자가 이미 정확해 유료 정제로 얻는 것이 없다
    (2026-10-15 디지털 PDF 311개를 Gemini 정제로 보내 크레딧 소진).

    이미지 렌더링·OCR·Vision API를 모두 건너뛰고 내장 텍스트를 그대로 읽는다.
    호출부(process_preview/_run_ocr)가 pdf_text_layer.analyze()로 디지털임을
    판별한 뒤 진입시킨다. 이후 정제(교정)·저장·이력 기록은 OCR 경로와 동일
    파이프라인을 재사용한다. common_outputs 와 동일한 6-튜플을 yield 한다.
    """
    elapsed = lambda: _fmt_elapsed(time.time() - start_time)
    total = len(pages_text)

    yield (
        _progress_html(0, total, "디지털 PDF 감지 — 텍스트 레이어 직접 추출 중...",
                       elapsed_str=elapsed()),
        "📄 텍스트 레이어를 직접 추출합니다 (OCR·API 없음 · 무료·오프라인).",
        "", None, gr.update(visible=False), None,
    )

    result = FileResult(source_path=file_path, output_path=None)
    step_logs: list[str] = []
    garbled = set(garbled_pages)
    reread = 0
    for i, txt in enumerate(pages_text):
        page_num = i + 1
        if page_num in garbled and read_page is not None:
            # 내장 글자가 깨진 쪽(검색 가능 스캔본의 불량 OCR) — 이미지로 다시 읽는다
            try:
                page_result, page_logs = read_page(page_num)
                if pdf_text_layer.is_garbled(page_result.corrected_text):
                    # 실측: 다시 읽어도 깨진 쪽은 장식 그림·손글씨 쪽이었다(세상의지혜 181쪽 등)
                    page_result.needs_review = True
                    page_result.review_reason = "다시 읽어도 글자가 깨짐 — 그림·장식 쪽일 수 있음"
                    page_logs.append(f"  ⚠ p.{page_num}: 다시 읽어도 글자가 깨짐 — 그림·장식 쪽인지 확인 필요")
                result.pages.append(page_result)
                step_logs.extend(page_logs)
                reread += 1
            except Exception as e:   # 렌더·OCR 실패 시 내장 글자라도 남긴다
                step_logs.append(f"  p.{page_num}: 다시 읽기 실패 → 내장 글자 사용 ({e})")
                result.pages.append(_finalize_digital(txt, page_num))
        elif (read_page is not None and page_fn is _finalize_digital
              and pdf_text_layer.real_chars(txt) < pdf_text_layer.MIN_PAGE_CHARS):
            # 글자 층이 거의 없는 쪽 — 그림만 있는 쪽·장 제목 쪽일 수 있어 이미지로 읽는다
            # (빈 쪽은 _process_page 의 빈 쪽 판정이 걸러낸다). 읽은 게 없으면 내장 글자라도 남긴다
            try:
                page_result, page_logs = read_page(page_num)
            except Exception as e:
                page_result, page_logs = None, [f"  p.{page_num}: 이미지 읽기 실패 → 내장 글자 사용 ({e})"]
            if page_result is None or page_result.is_blank or not page_result.corrected_text.strip():
                page_result = (_finalize_text(txt.strip(), page_num) if txt.strip()
                               else _finalize_digital(txt, page_num))
            result.pages.append(page_result)
            step_logs.extend(page_logs)
        else:
            result.pages.append(page_fn(txt, page_num))
        # 초고속이라 5페이지마다(또는 마지막)만 진행률 갱신
        if page_num == total or page_num % 5 == 0 or page_num in garbled:
            pct = int(page_num / total * 100) if total else 100
            yield (
                _progress_html(page_num, total,
                               f"{label}: 텍스트 레이어 추출 {page_num}/{total}p",
                               elapsed_str=elapsed()),
                _status_text(page_num, total, pct, step_logs, elapsed()),
                "", None, gr.update(visible=False), None,
            )

    text_pages  = sum(1 for p in result.pages if not p.is_blank)
    blank_count = total - text_pages
    step_logs.append("  ⚡ 텍스트 레이어 직접 추출 — OCR·API 미사용 (무료·오프라인)")
    if repaired_lines:
        pgs = sorted(repaired_lines)
        step_logs.append(f"  🔤 글자 정보가 깨진 글꼴(표·제목 등) {sum(repaired_lines.values())}줄은 이미지로 다시 읽음"
                         f" ({', '.join(map(str, pgs[:10]))}{'…' if len(pgs) > 10 else ''}쪽)")
    if reread:
        step_logs.append(f"  🔁 내장 글자가 깨진 {reread}쪽은 이미지로 다시 읽음"
                         f" ({', '.join(map(str, sorted(garbled)[:10]))}{'…' if len(garbled) > 10 else ''})")
    if noisy_pages and not cleanup:
        step_logs.append(f"  ⚠ 잡음·띄어쓰기 문제가 있는 {len(noisy_pages)}쪽이 교정 없이 저장됩니다"
                         " — '문장 정제'를 켜고 다시 처리하면 고쳐집니다")
    if blank_count:
        step_logs.append(
            f"  ⬜ 텍스트 없는 페이지 {blank_count}p 제외 (빈 페이지·이미지 전용)"
        )

    # ── 문서 전체 정제(교정) — OCR 경로와 동일(선택) ────────────────────────────
    # cleanup=True 면 추출 텍스트도 문서 맥락 교정을 적용한다.
    # 소스가 디지털·txt 면 모드와 무관하게 내장 규칙(설정 시 exaone3.5).
    cleaned_text = None
    cleaned_md = None      # .md 짝 — 차례를 찾았으면 맨 앞 차례 목록 + '#' 장·절 제목
    clean_note = ""
    ckpt = None
    crep: dict = {}
    content_pages = [p for p in result.pages if not p.is_blank]
    if cleanup and content_pages and text_cleaner.is_available(local=local_clean):
        ckpt = _CleanCheckpoint(file_path.stem, out_fmt)
        txt = page_fn is _finalize_text
        refine = _refine(result.pages, front_matter, out_fmt, step_logs,
                         {"name": file_path.name, "pages": None if txt else result.total_pages},
                         on_chunk=ckpt.append, source="txt" if txt else "digital", local=local_clean)
        try:
            while True:
                done_c, total_c = next(refine)
                yield (
                    # 진행률은 '구간' 기준 — 페이지 기준(=이미 100%)으로 그리면
                    # 정제가 남았는데도 화면이 완료처럼 보인다.
                    _progress_html(done_c, total_c,
                                   f"📝 문장 정제·교정 중 ({done_c}/{total_c} 구간)",
                                   elapsed_str=elapsed(), unit="구간"),
                    _status_text(total, total, 100, step_logs, elapsed())
                    + f"\n  📝 정제(교정) 진행: {done_c}/{total_c} 구간"
                    + f"\n  💾 중간 저장 중: {ckpt.path}",
                    "", None, gr.update(visible=False), None,
                )
        except StopIteration as stop:
            cleaned_text, cleaned_md, crep, clean_note = stop.value

    # ── 저장 ───────────────────────────────────────────────────────────────────
    yield (
        _progress_html(total, total, "결과 파일 저장 중...", elapsed_str=elapsed()),
        _status_text(total, total, 100, step_logs, elapsed()),
        "", None, gr.update(visible=False), None,
    )
    tmp_dir = Path(tempfile.mkdtemp(prefix="ocr_output_"))
    raw_path = None
    try:
        if cleaned_text:
            out_path = writer.write_plain(file_path, cleaned_text, tmp_dir, out_fmt)
            # 정제 전 원문(페이지 마커 포함)도 별도 보존 — 정제 단계에서 소실이
            # 생겨도 항상 원문으로 복구할 수 있는 안전망 (메시지성경 사고 재발 방지)
            try:
                raw_path = writer.write(result, tmp_dir / "raw", out_fmt)
            except Exception as e:
                # 안전망이 없다는 사실을 숨기면 '완료'만 보고 원문을 믿게 된다 — 표면화
                raw_path = None
                step_logs.append(f"  ⚠ 정제 전 원문 사본을 만들지 못했습니다(복구용 원문 없음): {e}")
        elif page_fn is _finalize_text:
            # txt 를 정제 없이 저장 — 문단 묶음일 뿐인 '쪽' 표시를 넣지 않는다
            plain = "\n\n".join(p.corrected_text for p in result.pages)
            out_path = writer.write_plain(file_path, plain, tmp_dir, out_fmt)
        else:
            out_path = writer.write(result, tmp_dir, out_fmt)
        md_src = None
        if md_pair:
            md_src = _md_pair_source(file_path, result, tmp_dir,
                                     cleaned_md or (plain if page_fn is _finalize_text else None))
    except Exception as e:
        if ckpt is not None:
            ckpt.close()   # 중간 저장분(_정제중)은 회수용으로 남긴다
        yield (_progress_html(total, total, "저장 오류"),
               f"❌ {e}\n   💾 정제 중간 저장분: {ckpt.path if ckpt else '없음'}",
               "", None, gr.update(visible=False), None)
        return

    if cleaned_text:
        preview = (cleaned_text[:4000] + "\n\n... (이하 생략)"
                   if len(cleaned_text) > 4000 else cleaned_text)
    else:
        preview = _build_preview(result)

    # ── 02_결과/ 확정 — 이력에 경로를 남기려고 기록보다 먼저 ──────────────────────
    results_path = _finalize_results(ckpt, cleaned_text, out_path, file_path.stem, step_logs, md_src)
    _save_notebooklm_parts(results_path, cleaned_md, step_logs)

    # ── storage: 결과 파일 영구 저장 + 이력 기록 ───────────────────────────────
    try:
        # 결과는 02_결과 한 곳에만 — 보관소 사본은 02_결과 저장이 실패했을 때만 만든다
        stored_path = results_path or storage_manager.save_result(out_path, file_path.name)
        if raw_path is not None:
            try:
                storage_manager.save_raw_copy(raw_path, stored_path)
            except Exception as e:
                step_logs.append(f"  ⚠ 정제 전 원문 사본을 보관소에 저장하지 못했습니다(복구용 원문 없음): {e}")
        stored_upload = (storage_manager.save_original(file_path, file_path.name)
                         if _should_save_original() else None)
        storage_manager.record(
            original_name   = file_path.name,
            result_path     = stored_path,
            upload_path     = stored_upload,
            pages_total     = total,
            pages_ocr       = text_pages,
            pages_blank     = blank_count,
            vision_pages    = 0,
            engine_mode     = "pdf_text_layer",
            file_size_bytes = file_path.stat().st_size,
            output_path     = results_path,
            clean_note      = clean_note,
        )
    except Exception as e:
        # 조용히 넘기면 화면엔 '완료'만 뜨고 파일은 없다 — 반드시 표면화한다.
        step_logs.append(f"  ⚠ 이력 보관소 저장 실패: {e}")

    total_el = elapsed()
    summary = [
        f"✅ 완료  |  {'텍스트 파일(OCR 없음)' if page_fn is _finalize_text else '디지털 PDF 텍스트 레이어 직접 추출'}"
        f"  |  총 소요: {total_el}",
        f"   전체 {total}p → 추출 {text_pages}p  ·  OCR·API 미사용 (무료)",
    ]
    if blank_count:
        summary.append(f"   ⬜ 텍스트 없는 페이지 제외: {blank_count}p")
    if cleaned_text:
        summary.append("   📝 문장 정제 적용됨")
    summary.append(f"   📁 저장 위치: {results_path or out_path}")
    if review_note := _save_review(results_path, content_pages, cleaned_text, crep):
        summary.append(review_note)
    if step_logs:
        summary.append("")
        summary.extend(step_logs[-5:])

    yield (
        _progress_html(total, total, f"완료  ·  총 {total_el}",
                       elapsed_str=total_el, done=True),
        "\n".join(summary),
        preview,
        _result_files(results_path) or str(out_path),
        gr.update(visible=False),
        None,
    )


# ══════════════════════════════════════════════════════════════════════════════
# ① 빠른 미리보기 (처음 N페이지)
# ══════════════════════════════════════════════════════════════════════════════

def process_preview(
    file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
    llm_correct, llm_budget, api_key_input, vision_first_str,
    cleanup=True, front_matter=False,
    progress: gr.Progress = gr.Progress(track_tqdm=False),
):
    vision_first = "Vision 우선" in str(vision_first_str)
    """처음 PREVIEW_PAGES 페이지만 OCR → 결과 표시 + 전체 처리 여부 안내.

    미리보기는 '속도 확인' 목적이라 정제(교정) 단계는 적용하지 않는다.
    정제는 전체 처리(🚀/✅ 계속) 시에만 실행된다(cleanup 인자는 시그니처
    호환을 위해 받되 여기서는 사용하지 않음)."""
    file_obj = _first_file(file_obj)   # 여러 개를 올렸으면 미리보기는 첫 파일만
    start_time = time.time()
    elapsed = lambda: _fmt_elapsed(time.time() - start_time)

    if file_obj is None:
        yield (_progress_html(0, 0, "대기", done=False),
               "⚠ 파일을 업로드해 주세요.", "", None,
               gr.update(visible=False), None)
        return

    if api_key_input.strip():
        claude_vision.set_session_key(api_key_input)

    file_path = Path(file_obj.name)
    out_fmt, md_pair = _parse_fmt(fmt)
    file_mb   = file_path.stat().st_size / 1_048_576

    # ── 디지털 PDF 우선 경로 ──────────────────────────────────────────────────
    # 텍스트 레이어가 있으면 렌더·OCR·API 없이 즉시 전체 추출한다(미리보기/이어서
    # 분할 불필요). 스캔 PDF는 is_digital=False → 아래 일반 미리보기 경로로 진행.
    if file_path.suffix.lower() == ".pdf" and pdf_text_layer.is_available():
        _info = pdf_text_layer.analyze(file_path, repair=True)
        if _info and _info.is_digital:
            yield from _run_digital_pdf(
                file_path, _info.pages, out_fmt, cleanup, front_matter, start_time,
                label="디지털 PDF 추출", md_pair=md_pair,
                garbled_pages=_info.garbled_pages, noisy_pages=_info.noisy_pages,
                repaired_lines=_info.repaired_lines,
                read_page=_page_reader(file_path, lang, no_preprocess, no_fallback, no_figure,
                                       llm_correct, llm_budget, vision_first),
            )
            return

    # 사전 경고 구성 (렌더링 없이 페이지 수만 조회 — 즉시)
    pre_warnings: list[str] = []
    plan_notes: list[str] = []
    if file_mb >= WARN_SIZE_MB:
        pre_warnings.append(f"⚠ 대용량 파일 ({file_mb:.1f} MB)")

    yield (
        _progress_html(0, 0, "파일 분석 중...", elapsed_str=elapsed()),
        "\n".join(pre_warnings) if pre_warnings else "📂 파일을 읽는 중...",
        "", None, gr.update(visible=False), None,
    )

    # 페이지 계획 — 미리보기는 앞 PREVIEW_PAGES만 지연 렌더(전체 책 변환 안 함)
    try:
        total, pages = _page_plan(file_path, start_page=1, max_pages=PREVIEW_PAGES, notes=plan_notes)
    except Exception as load_err:
        yield (
            _progress_html(0, 0, "오류", elapsed_str=elapsed()),
            f"❌ 파일 오류: {load_err}", "", None, gr.update(visible=False), None,
        )
        return

    sample_count  = min(PREVIEW_PAGES, total)
    result        = FileResult(source_path=file_path, output_path=None)
    step_logs: list[str] = list(plan_notes)

    # 샘플 페이지 OCR (지연 렌더링 이터레이터)
    processed = 0
    for page_num, image in pages:
        done = processed
        pct  = int(done / sample_count * 100) if sample_count else 0

        yield (
            _progress_html(done, sample_count,
                           f"미리보기 {page_num}/{sample_count}페이지 처리 중...",
                           elapsed_str=elapsed()),
            _status_text(page_num, sample_count, pct, step_logs, elapsed()),
            "", None, gr.update(visible=False), None,
        )
        progress((done / sample_count) if sample_count else 0,
                 desc=f"미리보기 {page_num}/{sample_count}")

        # 빠른 모드로 처리
        # Vision 우선 모드이면 전처리 불필요, quick=False여도 Vision이 먼저 실행
        page_result, page_logs = _process_page(
            image, page_num, lang, no_preprocess, no_fallback,
            no_figure=True,
            llm_correct=False, llm_budget=0,
            quick=(not vision_first),   # Vision 우선이면 quick 전처리 불필요
            vision_first=vision_first,
        )
        result.pages.append(page_result)
        step_logs.extend(page_logs)
        processed += 1

        pct = int(processed / sample_count * 100) if sample_count else 100
        yield (
            _progress_html(processed, sample_count,
                           f"미리보기 {page_num}/{sample_count}페이지 완료",
                           elapsed_str=elapsed()),
            _status_text(page_num, sample_count, pct, step_logs, elapsed()),
            "", None, gr.update(visible=False), None,
        )
        progress((processed / sample_count) if sample_count else 1.0)

    # 미리보기 결과 저장
    tmp_dir  = Path(tempfile.mkdtemp(prefix="ocr_preview_"))
    out_path = writer.write(result, tmp_dir, out_fmt)

    # 미리보기: corrected_text(이미 전체 체인 처리 완료)에서 직접 조합
    # → 파일 재처리 없이 처리 결과 그대로 표시 (이중 처리 방지)
    preview = _build_preview(result)

    review_count = sum(1 for p in result.pages if p.needs_review)

    # 전체 처리 안내 패널 HTML
    remain = total - sample_count
    if remain > 0:
        avg_s     = (time.time() - start_time) / max(1, sample_count)
        remain_lo = _fmt_elapsed(avg_s * remain * 0.8)
        remain_hi = _fmt_elapsed(avg_s * remain * 1.5)
        quality_warn = ""
        if review_count:
            quality_warn = (
                f'<p style="color:#b45309;margin:6px 0 0">⚠ 미리보기 {sample_count}페이지 중 '
                f'{review_count}페이지 검토 필요 — {claude_vision.provider_label()} 폴백 권장</p>'
            )
        continue_html = f"""
<div class="continue-panel">
  <p style="font-weight:600;font-size:0.95rem;color:#15803d;margin:0 0 6px">
    ✅ 미리보기 완료 — 처음 {sample_count}페이지 추출 결과를 확인하세요.
  </p>
  <p style="color:#374151;margin:4px 0">
    📄 전체 <b>{total}페이지</b> 중 <b>{remain}페이지</b> 남음
    &nbsp;·&nbsp; 추가 예상 소요: <b>{remain_lo} ~ {remain_hi}</b>
  </p>
  {quality_warn}
  <p style="color:#6b7280;font-size:0.82rem;margin:8px 0 0">
    결과가 괜찮으면 위의 <b>「전체 처리」</b> 버튼으로 처음부터 끝까지 처리하세요.
  </p>
</div>"""
    else:
        continue_html = f"""
<div class="continue-panel">
  <p style="font-weight:600;color:#15803d;margin:0">
    ✅ 전체 {total}페이지 미리보기 완료 (파일이 {total}페이지 이하)
  </p>
</div>"""

    blank_count_preview = sum(1 for p in result.pages if p.is_blank)
    status_summary = [
        f"미리보기 완료: {sample_count}/{total}페이지  |  경과: {elapsed()}",
    ]
    if blank_count_preview:
        status_summary.append(f"⬜ 빈 페이지 {blank_count_preview}p 건너뜀")
    if review_count:
        status_summary.append(f"⚠ 검토 필요 페이지: {review_count}p")
    status_summary.extend(step_logs[-4:])

    yield (
        _progress_html(sample_count, total,
                       f"미리보기 완료 ({sample_count}/{total}p)",
                       elapsed_str=elapsed()),
        "\n".join(status_summary),
        preview,
        str(out_path),
        gr.update(visible=(remain > 0), value=continue_html),
        None,   # 전 페이지 캐시 보관 안 함 — '계속'은 지연 렌더로 이어서 처리(메모리 절약)
    )
    progress((sample_count / total) if total else 1.0)


# ══════════════════════════════════════════════════════════════════════════════
# ② 전체 처리 (처음부터 전체 or 미리보기 이후 이어서)
# ══════════════════════════════════════════════════════════════════════════════

def process_full(
    file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
    llm_correct, llm_budget, api_key_input, vision_first_str,
    cleanup=True, front_matter=False,
    progress: gr.Progress = gr.Progress(track_tqdm=False),
):
    """전체 페이지 처리 (처음부터)."""
    vision_first = "Vision 우선" in str(vision_first_str)
    yield from _run_ocr(
        file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
        llm_correct, llm_budget, api_key_input,
        cached_images=None, start_page=1, label="전체 처리",
        vision_first=vision_first, cleanup=cleanup, front_matter=front_matter,
        progress=progress,
    )


def _enrich_summary(r: dict) -> str:
    bits = [r["상태"], f"보강 {r['합격']}쪽", f"구글 전송 {r['보낼']}쪽"]
    if r["불합격"]:
        bits.append(f"불합격 {len(r['불합격'])}쪽(옛 글 그대로)")
    return " · ".join(bits)


def _with_enrich(gen, enrich_on, file_obj):
    """① 처리 끝에 표·도식 보강을 잇는다(intent 2026-12-12, 선택 칸을 켰을 때만 — 켠 것이 구글 전송 동의다).
    처리 결과(.md)마다 표·도식 쪽을 Antigravity 로 다시 받아 바꿔 넣고 전송 쪽 수를 상태에 적는다.
    ② 일괄 처리는 이 함수를 거치지 않는다(로컬 전용)."""
    last = None
    for last in gen:
        yield last
    if not enrich_on or not last or not last[3]:
        return
    bar, status, preview, out, cont, imgs = last
    mds = [Path(p) for p in ([out] if isinstance(out, str) else out) if str(p).lower().endswith(".md")]
    if not mds:
        yield (bar, status + "\n   표·도식 보강: 건너뜀 — 저장 형식이 md 일 때만 합니다.", preview, out, cont, imgs)
        return
    if (why := agy_enrich.ready()):
        yield (bar, status + f"\n   표·도식 보강: 건너뜀 — {why} (② 탭의 「표·도식 보강」에서 따로 할 수 있습니다)",
               preview, out, cont, imgs)
        return
    uploads = {Path(f.name).name: Path(f.name) for f in _as_file_list(file_obj)
               if str(f.name).lower().endswith(".pdf")}
    if _enrich_alive():
        yield (bar, status + "\n   표·도식 보강: 건너뜀 — 앞 보강이 아직 마무리 중입니다(② 탭에서 다시 실행).",
               preview, out, cont, imgs)
        return
    agy_enrich.STOP.clear()
    notes = []
    for md in mds:
        try:     # 결과 파일을 못 읽어도 이미 끝난 처리 결과를 가리지 않게(Gemini 검토 2026-12-13)
            _, meta, _ = figure_enrich._load(md)
            pdf = (uploads.get((meta or {}).get("source"))
                   or (next(iter(uploads.values())) if len(uploads) == 1 else None))
        except Exception as e:
            notes.append(f"   표·도식 보강({md.name}): ⚠ 실패 — {type(e).__name__}: {e}")
            continue
        box, state = {}, {"i": 0, "n": 0}

        def work(md=md, pdf=pdf, box=box, state=state):
            try:
                box["r"] = agy_enrich.run_book(md, model=config.get("enrich_model"), pdf=pdf,
                                               progress=lambda i, n: state.update(i=i, n=n))
            except Exception as e:   # 보강 실패가 이미 끝난 처리 결과를 가리지 않게
                box["e"] = f"{type(e).__name__}: {e}"

        t = threading.Thread(target=work, name="figure-enrich", daemon=True)
        t.start()
        try:
            while t.is_alive():
                t.join(2.0)
                yield (_progress_html(state["i"], state["n"], f"표·도식 보강 중 — {md.name}"),
                       status + f"\n   표·도식 보강 중: {state['i']}/{state['n'] or '?'}쪽 (몇 쪽씩 묶어 보냄, 구글 전송)",
                       preview, out, cont, imgs)
        finally:
            if t.is_alive():         # '처리 중단' — 보내던 쪽까지만 받고 멈춘다(받은 쪽은 보관돼 ② 탭에서 이어서)
                agy_enrich.STOP.set()
        notes.append(f"   표·도식 보강({md.name}): "
                     + (_enrich_summary(box["r"]) if "r" in box else f"⚠ 실패 — {box.get('e', '알 수 없음')}"))
    yield (bar, "\n".join([status, *notes]), preview, out, cont, imgs)


def process_full_or_queue(
    file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
    llm_correct, llm_budget, api_key_input, vision_first_str,
    cleanup=True, front_matter=False, enrich=False,
    progress: gr.Progress = gr.Progress(track_tqdm=False),
):
    """① 탭 '전체 처리'. ② 일괄 처리 대기열이 돌고 있으면 겹치지 않게 대기열 끝에 넣는다.
    여러 파일을 올렸으면 올린 순서대로 하나씩 처리한다. enrich: 끝에 표·도식 보강(① 에서 직접 돌릴 때만)."""
    yield from _with_enrich(_full_or_queue(
        file_obj, lang, fmt, no_preprocess, no_fallback, no_figure, llm_correct, llm_budget, api_key_input,
        vision_first_str, cleanup, front_matter, progress), enrich, file_obj)


def _full_or_queue(
    file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
    llm_correct, llm_budget, api_key_input, vision_first_str,
    cleanup, front_matter, progress,
):
    rest = (lang, fmt, no_preprocess, no_fallback, no_figure,
            llm_correct, llm_budget, api_key_input, vision_first_str)
    files = _as_file_list(file_obj)
    if files and batch_runner.busy():
        batch_runner.submit([f.name for f in files], rest,
                            {"cleanup": cleanup, "front_matter": front_matter})
        yield (_progress_html(0, 0, "대기열에 추가됨"),
               "② 일괄 처리 대기열이 돌고 있어 끝에 추가했습니다. ② 탭에서 진행 상황을 볼 수 있습니다.\n"
               "(대기열로 넘어간 파일은 표·도식 보강을 하지 않습니다 — 끝난 뒤 ② 처리 탭의 「표·도식 보강」에서 실행하세요.)",
               "", None, gr.update(visible=False), None)
        return
    batch_runner.direct_running.set()
    try:
        if len(files) <= 1:
            yield from process_full(files[0] if files else None, *rest, cleanup=cleanup,
                                    front_matter=front_matter, progress=progress)
        else:
            yield from _process_many(files, rest, cleanup, front_matter, progress)
    finally:
        batch_runner.direct_running.clear()


def _as_file_list(files) -> list:
    """① 탭 파일 입력(여러 개 허용) → 리스트. 단일 값(② 대기열의 SimpleNamespace 등)도 받는다."""
    if not files:
        return []
    return list(files) if isinstance(files, list) else [files]


def _first_file(files):
    lst = _as_file_list(files)
    return lst[0] if lst else None


def _process_many(files: list, rest: tuple, cleanup, front_matter, progress):
    """여러 파일을 차례로 전체 처리. 한 파일이 실패해도 다음 파일로 넘어간다."""
    n = len(files)
    saved: list[str] = []
    failed: list[str] = []
    preview = ""
    for i, f in enumerate(files, 1):
        name = Path(f.name).name
        head = f"[{i}/{n}] {name}"
        last = None
        try:
            for last in process_full(f, *rest, cleanup=cleanup, front_matter=front_matter,
                                     progress=progress):
                bar, status, preview_i, out, _cont, _imgs = last
                yield (bar, f"{head}\n{status}", preview_i or preview,
                       saved + [str(out)] if out else (saved or None),
                       gr.update(visible=False), None)
        except Exception as e:   # 한 파일의 실패가 나머지 파일을 막지 않게
            failed.append(f"{name} — {type(e).__name__}: {e}")
            continue
        out = last[3] if last else None
        if out:
            saved.append(str(out))
            preview = last[2] or preview
        else:
            failed.append(f"{name} — {_last_status_line(last[1]) if last else '결과 없음'}")
    summary = [f"여러 파일 처리 끝: 성공 {len(saved)}개 / 실패 {len(failed)}개 (전체 {n}개)"]
    summary += [f"✅ {Path(p).name}" for p in saved]
    summary += [f"❌ {x}" for x in failed]
    yield (_progress_html(n, n, f"{n}개 파일 처리 완료"), "\n".join(summary), preview,
           saved or None, gr.update(visible=False), None)


def _last_status_line(text) -> str:
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def process_continue(
    file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
    llm_correct, llm_budget, api_key_input, vision_first_str,
    cleanup, front_matter,
    images_state, enrich=False,
    progress: gr.Progress = gr.Progress(track_tqdm=False),
):
    """미리보기 이후 나머지 페이지를 이어서 처리."""
    file_obj = _first_file(file_obj)   # 미리보기와 같은 첫 파일
    vision_first = "Vision 우선" in str(vision_first_str)
    batch_runner.direct_running.set()   # 대기열은 이 처리가 끝날 때까지 다음 파일을 시작하지 않는다
    try:
        yield from _with_enrich(_run_ocr(
            file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
            llm_correct, llm_budget, api_key_input,
            cached_images=images_state, start_page=PREVIEW_PAGES + 1,
            label="이어서 전체 처리",
            vision_first=vision_first, cleanup=cleanup, front_matter=front_matter,
            progress=progress,
        ), enrich, file_obj)
    finally:
        batch_runner.direct_running.clear()


def _run_ocr(
    file_obj, lang, fmt, no_preprocess, no_fallback, no_figure,
    llm_correct, llm_budget, api_key_input,
    cached_images, start_page: int, label: str,
    vision_first: bool = False,
    cleanup: bool = False,
    front_matter: bool = False,
    progress = None,
):
    """공통 OCR 처리 루프. cached_images 있으면 PDF 재변환 생략."""
    start_time = time.time()
    elapsed    = lambda: _fmt_elapsed(time.time() - start_time)

    if file_obj is None:
        yield (_progress_html(0, 0, "대기"), "", "", None, gr.update(visible=False), None)
        return

    if api_key_input.strip():
        claude_vision.set_session_key(api_key_input)

    file_path = Path(file_obj.name)
    out_fmt, md_pair = _parse_fmt(fmt)
    file_mb   = file_path.stat().st_size / 1_048_576

    # ── 텍스트 파일(.txt) — 이미 읽은 본문: OCR 없이 문장 정제·저장·기록만 한다 ──
    if file_path.suffix.lower() == ".txt":
        yield from _run_digital_pdf(
            file_path, _text_pages(unicodedata.normalize("NFC", _read_txt(file_path))),
            out_fmt, cleanup, front_matter, start_time,
            label="텍스트 파일 정제", page_fn=_finalize_text, md_pair=md_pair,
        )
        return

    # ── 디지털 PDF 우선 경로 (신규 처리 시에만; 이어서-처리는 이미지 캐시 사용) ──
    # 텍스트 레이어가 있으면 렌더·OCR·Vision API를 건너뛰고 즉시 직접 추출한다.
    # 스캔 PDF는 is_digital=False → 아래 기존 OCR 경로로 자동 전환.
    if not cached_images and file_path.suffix.lower() == ".pdf" and pdf_text_layer.is_available():
        _info = pdf_text_layer.analyze(file_path, repair=True)
        if _info and _info.is_digital:
            yield from _run_digital_pdf(
                file_path, _info.pages, out_fmt, cleanup, front_matter, start_time,
                label=label, md_pair=md_pair,
                garbled_pages=_info.garbled_pages, noisy_pages=_info.noisy_pages,
                repaired_lines=_info.repaired_lines,
                read_page=_page_reader(file_path, lang, no_preprocess, no_fallback, no_figure,
                                       llm_correct, llm_budget, vision_first),
            )
            return

    pre_warnings: list[str] = []
    plan_notes: list[str] = []
    if file_mb >= WARN_SIZE_MB and not cached_images:
        pre_warnings.append(f"⚠ 대용량 파일 ({file_mb:.1f} MB)")

    # 페이지 계획 (대용량 PDF는 지연 렌더링 — 전 페이지 일괄 변환/메모리 점유 없음)
    restored, resume_src = [], None
    if cached_images:
        total = len(cached_images)

        def _src():
            for k, img in enumerate(cached_images[start_page - 1:]):
                yield start_page + k, img

        pages = _src()
    else:
        yield (
            _progress_html(0, 0, "파일 분석 중...", elapsed_str=elapsed()),
            "\n".join(pre_warnings) if pre_warnings else "📂 파일을 읽는 중...",
            "", None, gr.update(visible=False), None,
        )
        # 끊긴 앞 실행의 OCR 복구본이 있으면 읽은 쪽은 건너뛴다 — 유료 Vision 재호출 방지(2026-11-02)
        restored, resume_src = _resume_pages(file_path.stem) if start_page == 1 else ([], None)
        try:
            total, pages = _page_plan(file_path, start_page=start_page + len(restored), notes=plan_notes)
            if len(restored) >= total:   # 원본보다 쪽이 많은 복구본 — 이름만 같은 다른 책
                restored, resume_src = [], None
                plan_notes.clear()
                total, pages = _page_plan(file_path, start_page=start_page, notes=plan_notes)
        except Exception as load_err:
            yield (
                _progress_html(0, 0, "오류", elapsed_str=elapsed()),
                f"❌ 파일 오류: {load_err}", "", None, gr.update(visible=False), None,
            )
            return

    result      = FileResult(source_path=file_path, output_path=None)
    step_logs: list[str] = list(plan_notes)

    processed = 0
    # OCR 원문을 쪽마다 02_결과/{원본명}_OCR중.txt 에 쌓는다 — 중단·크래시에도 이미 읽은
    # 쪽(유료 Vision 포함)이 남는다. 정상 확정 후 지운다. (QA ISSUE-B, 2026-10-03)
    ocr_ckpt = _CleanCheckpoint(file_path.stem, OutputFormat.TXT, suffix="OCR중")
    if restored:   # 복원 쪽도 이번 복구본에 옮겨 적는다 — 또 끊겨도 한 파일에 다 남게
        for p in restored:
            ocr_ckpt.append(_ckpt_chunk(p))
        result.pages.extend(restored)
        start_page += len(restored)
        step_logs.append(f"  ♻ 앞 실행 복구본에서 {len(restored)}쪽 복원 — {start_page}쪽부터 이어서 "
                         f"({resume_src.name})")
    vision_budget = None if vision_first else _VisionBudget(total)
    def _read(image, page_num):
        try:
            return _process_page(
                image, page_num, lang, no_preprocess, no_fallback, no_figure,
                llm_correct, llm_budget, vision_first=vision_first,
                vision_budget=vision_budget,
                correct=False,          # 1차는 판독 원문만 — 쪽 교정은 다 읽은 뒤(후처리의 첫 단계)
            )
        except Exception as page_err:   # 한 쪽의 예외가 파일 전체를 죽이지 않게 — 검토 필요로 남김
            return _failed_page(page_num, f"처리 오류: {page_err}")

    # 쪽 읽기를 parallel_workers 개까지 동시에 보낸다(Vision 1쪽 약 8초 — 대부분 응답 대기).
    # 이미지는 이 스레드에서 차례로 그리고(렌더러는 스레드 안전이 아님), 결과는 쪽 순서대로
    # 저장한다. 동시에 메모리에 있는 쪽 이미지는 최대 workers 장.
    workers = config.get_parallel_workers()
    page_timeout = config.get_page_timeout_s()
    executor = ThreadPoolExecutor(max_workers=workers)
    inflight: deque = deque()
    render_err = None
    page_iter = iter(pages)
    try:
        while True:
            while len(inflight) < workers and render_err is None:
                try:
                    page_num, image = next(page_iter)
                except StopIteration:
                    break
                except Exception as e:   # 손상 페이지 렌더 실패 등 — 읽은 쪽까지는 저장
                    render_err = e
                    break
                inflight.append((page_num, executor.submit(contextvars.copy_context().run, _read, image, page_num)))
            if not inflight:
                break
            page_num, fut = inflight.popleft()
            before = start_page - 1 + processed
            pct    = int(before / total * 100) if total else 0

            yield (
                _progress_html(before, total,
                               f"{label}: {page_num}/{total}페이지 처리 중...",
                               elapsed_str=elapsed()),
                _status_text(page_num, total, pct, step_logs, elapsed()),
                "", None, gr.update(visible=False), None,
            )
            progress((before / total) if total else 0, desc=f"{page_num}/{total}")

            try:
                page_result, page_logs = fut.result(timeout=page_timeout)
            except FuturesTimeout:   # 응답 없는 쪽 하나가 책 전체를 세우지 않게(2026-11-02)
                page_result, page_logs = _failed_page(page_num, f"시간 초과({page_timeout:.0f}초 응답 없음)")
            result.pages.append(page_result)
            step_logs.extend(page_logs)
            ocr_ckpt.append(_ckpt_chunk(page_result))
            processed += 1

            done_total = start_page - 1 + processed
            pct = int(done_total / total * 100) if total else 100

            # 남은 시간 추정
            elapsed_s    = time.time() - start_time
            avg_per_page = elapsed_s / processed
            remain_pages = total - done_total
            remain_str   = f"\n  남은 시간 약 {_fmt_elapsed(avg_per_page * remain_pages)}" if remain_pages > 0 else ""

            yield (
                _progress_html(done_total, total,
                               f"{label}: {page_num}/{total}페이지 완료",
                               elapsed_str=elapsed()),
                _status_text(page_num, total, pct, step_logs, elapsed()) + remain_str,
                "", None, gr.update(visible=False), None,
            )
            progress((done_total / total) if total else 1.0)
    finally:
        # 중단(제너레이터 close) 시 아직 안 보낸 쪽은 취소 — 이미 보낸 쪽만 마저 끝난다
        executor.shutdown(wait=False, cancel_futures=True)
        ocr_ckpt.close()   # 쪽 기록 끝 — 중단돼도 '쓰는 중'에서 빼야 다음 실행이 이어받는다
    if render_err is not None:
        step_logs.append(f"  ⚠ {start_page + processed}쪽 이후를 읽지 못해 중단 — "
                         f"처리한 {processed}쪽만 저장합니다 ({render_err})")
    # 앞부분만 읽은 결과는 '완료'가 아니다 — 이름에 미완 표시, OCR 복구본 유지, 처리 기록에 넣지 않음
    out_stem = file_path.stem + ("_미완" if render_err is not None else "")

    # ── 1차 끝: 쪽 원문 파일 — 읽은 쪽(판독 원문 줄 그대로·표·검토 표시)을 남겨, 여기부터의 후처리를
    # OCR 없이 다시 돌릴 수 있게 한다(tools/reprocess_book.py). intent 2026-11-10 정제-후처리-통합
    page_meta = {"source": file_path.name, "total_pages": total, "read_at": time.strftime('%Y-%m-%d %H:%M:%S'),
                 "options": {"lang": lang, "vision_first": vision_first, "dpi": config.get_default_dpi(),
                             "cleanup": cleanup, "front_matter": front_matter, "llm_correct": llm_correct},
                 "notes": plan_notes}
    page_file = _save_page_file(out_stem, result.pages, page_meta, step_logs)
    # ── 후처리 시작: 쪽 교정 — 읽을 때 미룬 것을 여기서 한 번에(글자만으로 되는 일) ──────────
    _correct_pages(result.pages, llm_correct, llm_budget, step_logs)
    if llm_correct and page_file is not None:   # 유료 교정본은 다시 만들 수 없다 — 쪽 원문 파일에 함께 남긴다
        page_file = _save_page_file(out_stem, result.pages, page_meta, step_logs, page_file)

    # ── 문서 전체 정제(교정) ────────────────────────────────────────────────
    # 쪽 교정본을 문서 전체 맥락에서 정제(_refine):
    #   쪽번호·러닝헤더 제거 · 페이지 넘김으로 잘린 단어/문단 복원 · 띄어쓰기·맞춤법.
    # 결과가 있으면 '마커 없는 클린 플레인텍스트'로 저장한다.
    cleaned_text = None
    cleaned_md = None      # .md 짝 — 차례를 찾았으면 맨 앞 차례 목록 + '#' 장·절 제목
    proof_reads = None     # 대조 교정에 쓴 판독 — '검토 필요 쪽 다시 읽기'가 다시 쓴다
    clean_note = ""
    ckpt = None
    crep: dict = {}
    content_pages = [p for p in result.pages if not p.is_blank]
    # 정제는 읽는 방식과 상관없이 내장 규칙 — Gemini OCR 결과도 이미 깨끗해 유료 정제 이득이 작다(사용자 결정 2026-10-15)
    if cleanup and content_pages and text_cleaner.is_available(local=True):
        ckpt = _CleanCheckpoint(out_stem, out_fmt)
        refine = _refine(result.pages, front_matter, out_fmt, step_logs,
                         {"name": file_path.name, "pages": result.total_pages}, on_chunk=ckpt.append)
        try:
            while True:
                done_c, total_c = next(refine)
                yield (
                    # 진행률은 '구간' 기준 — 페이지 기준(=이미 100%)으로 그리면
                    # 정제가 남았는데도 화면이 완료처럼 보인다.
                    _progress_html(done_c, total_c,
                                   f"📝 문장 정제·교정 중 ({done_c}/{total_c} 구간)",
                                   elapsed_str=elapsed(), unit="구간"),
                    _status_text(total, total, 100, step_logs, elapsed())
                    + f"\n  📝 정제(교정) 진행: {done_c}/{total_c} 구간 (페이지 잡음 제거·띄어쓰기·맞춤법)"
                    + f"\n  💾 중간 저장 중: {ckpt.path}",
                    "", None, gr.update(visible=False), None,
                )
        except StopIteration as stop:
            cleaned_text, cleaned_md, crep, clean_note = stop.value
        proof = _proofread(file_path, result.pages, (cleaned_text, cleaned_md), step_logs)
        try:
            while True:
                next(proof)
                yield (
                    _progress_html(total, total, "✍ 띄어쓰기·맞춤법 대조 중 — 같은 쪽을 한 번 더 읽음(쪽당 약 1초)", elapsed_str=elapsed()),
                    _status_text(total, total, 100, step_logs, elapsed()),
                    "", None, gr.update(visible=False), None,
                )
        except StopIteration as stop:
            (cleaned_text, cleaned_md), proof_reads = stop.value
        finally:
            proof.close()
    elif cleanup:
        step_logs.append("  ⚠ 정제 건너뜀 — Ollama 텍스트 모델(exaone3.5) 응답 없음 — Ollama 실행 확인")

    # 저장
    yield (
        _progress_html(total, total, "결과 파일 저장 중...", elapsed_str=elapsed()),
        _status_text(total, total, 100, step_logs, elapsed()),
        "", None, gr.update(visible=False), None,
    )
    tmp_dir = Path(tempfile.mkdtemp(prefix="ocr_output_"))
    raw_path = None
    try:
        if cleaned_text:
            out_path = writer.write_plain(file_path, cleaned_text, tmp_dir, out_fmt)
            # 정제 전 원문(페이지 마커 포함)도 별도 보존 — 정제 단계에서 소실이
            # 생겨도 항상 원문으로 복구할 수 있는 안전망 (메시지성경 사고 재발 방지)
            try:
                raw_path = writer.write(result, tmp_dir / "raw", out_fmt)
            except Exception as e:
                # 안전망이 없다는 사실을 숨기면 '완료'만 보고 원문을 믿게 된다 — 표면화
                raw_path = None
                step_logs.append(f"  ⚠ 정제 전 원문 사본을 만들지 못했습니다(복구용 원문 없음): {e}")
        else:
            # 정제 없이 저장하는 결과물에도 쪽 머리·꼬리('2장 …19'·'1582부의사결정')를 뗀다 —
            # 예전엔 정제 경로에서만 떼어 RapidOCR 결과물은 표본 40쪽 중 28쪽에 남았다(2026-10-14)
            for page, text in zip(content_pages, text_cleaner.strip_running_headers(
                    [p.corrected_text for p in content_pages])):
                page.corrected_text = text
            out_path = writer.write(result, tmp_dir, out_fmt)
        md_src = _md_pair_source(file_path, result, tmp_dir, cleaned_md or None) if md_pair else None
    except Exception as e:
        if ckpt is not None:
            ckpt.close()   # 중간 저장분(_정제중)은 회수용으로 남긴다
        yield (_progress_html(total, total, "저장 오류"),
               f"❌ {e}\n   💾 정제 중간 저장분: {ckpt.path if ckpt else '없음'}",
               "", None, gr.update(visible=False), None)
        return

    # 미리보기: 정제본이 있으면 정제본을, 없으면 corrected_text 조합을 표시
    if cleaned_text:
        preview = (cleaned_text[:4000] + "\n\n... (이하 생략)"
                   if len(cleaned_text) > 4000 else cleaned_text)
    else:
        preview = _build_preview(result)
    review_count = sum(1 for p in result.pages if p.needs_review)
    vision_count = sum(1 for p in result.pages
                       if p.engine in (OCREngine.GEMINI, OCREngine.CLAUDE_VISION, OCREngine.OLLAMA))
    blank_count  = sum(1 for p in result.pages if p.is_blank)
    ocr_count    = len(result.pages) - blank_count
    total_el     = elapsed()

    # ── 02_결과/ 확정 — 이력에 경로를 남기려고 기록보다 먼저 ──────────────────────
    results_path = _finalize_results(ckpt, cleaned_text, out_path, out_stem, step_logs, md_src)
    _save_notebooklm_parts(results_path, cleaned_md, step_logs)
    ocr_ckpt.close()
    if results_path is not None and render_err is None:   # 다 읽고 확정됐을 때만 OCR 복구본을 지운다
        ocr_ckpt.path.unlink(missing_ok=True)
        if resume_src is not None:          # 이어 받은 앞 실행 복구본도 — 내용은 이번 복구본에 옮겨 적었다
            try:
                resume_src.unlink(missing_ok=True)
            except OSError as e:            # 지우지 못해도 결과는 이미 확정 — 기록까지 마친다
                step_logs.append(f"  ⚠ 이어받은 복구본을 지우지 못함(손으로 지워도 됩니다): {resume_src.name} ({e})")

    # ── storage: 결과 파일 영구 저장 + 이력 기록 ─────────────────────────────
    stored_path   = None
    stored_upload = None
    try:
        # 결과는 02_결과 한 곳에만 — 보관소 사본은 02_결과 저장이 실패했을 때만 만든다
        stored_path = results_path or storage_manager.save_result(out_path, file_path.name)
        if raw_path is not None:
            try:
                storage_manager.save_raw_copy(raw_path, stored_path)
            except Exception as e:
                step_logs.append(f"  ⚠ 정제 전 원문 사본을 보관소에 저장하지 못했습니다(복구용 원문 없음): {e}")
        if page_file is not None:   # 쪽 원문 파일을 결과 이름과 짝 이름으로(임시 이름 → 결과이름_쪽원문.json)
            try:
                os.replace(page_file, storage_manager.page_file_path(stored_path))
            except OSError as e:
                step_logs.append(f"  ⚠ 쪽 원문 파일 이름을 결과에 맞추지 못했습니다({page_file.name}): {e}")
        if _should_save_original():
            stored_upload = storage_manager.save_original(file_path, file_path.name)
        if render_err is None:
            storage_manager.record(
                original_name   = file_path.name,
                result_path     = stored_path,
                upload_path     = stored_upload,
                pages_total     = total,
                pages_ocr       = ocr_count,
                pages_blank     = blank_count,
                vision_pages    = vision_count,
                engine_mode     = "vision_first" if vision_first else "rapidocr_first",
                file_size_bytes = file_path.stat().st_size,
                output_path     = results_path,
                clean_note      = clean_note,
            )
    except Exception as e:
        # 조용히 넘기면 화면엔 '완료'만 뜨고 파일은 없다 — 반드시 표면화한다.
        step_logs.append(f"  ⚠ 이력 보관소 저장 실패: {e}")

    # '검토 필요 쪽 다시 읽기'는 ① 탭 버튼 — ② 일괄 작업이 끝날 때 그 상태를 지우거나 덮지 않는다
    # (다시 읽기 도중 일괄 책이 끝나 KeyError 로 유료 다시 읽기 결과를 잃던 것, 감사 20번)
    if not threading.current_thread().name.startswith("batch-runner"):
        _LAST_REVIEW.clear()
        if review_count:
            _LAST_REVIEW.update(file=str(file_path), result=result, cleanup=cleanup,
                                front_matter=front_matter, out_fmt=out_fmt, md_pair=md_pair,
                                lang=lang, total=total, page_meta=page_meta, proof_reads=proof_reads)

    head = (f"⚠ 부분 저장  |  전체 {total}p 중 {start_page - 1 + processed}p까지만 처리 — 다시 처리해 주세요"
            if render_err is not None else "✅ 완료")
    summary = [
        f"{head}  |  전체 {total}p → OCR 처리 {ocr_count}p  |  총 소요: {total_el}",
        f"   Vision 처리: {vision_count}p",
    ]
    if blank_count:
        summary.append(f"   ⬜ 빈 페이지 건너뜀: {blank_count}p (크레딧 절약)")
    if review_count:
        summary.append(f"   ⚠ 검토 필요: {review_count}p (출력 파일 상단 참조)")
    summary.append(f"   📁 저장 위치: {results_path or out_path}")
    if review_note := _save_review(results_path, content_pages, cleaned_text, crep):
        summary.append(review_note)
    if step_logs:
        summary.append("")
        summary.extend(step_logs[-5:])

    yield (
        _progress_html(total, total, f"완료  ·  총 {total_el}",
                       elapsed_str=total_el, done=True),
        "\n".join(summary),
        preview,
        _result_files(results_path) or str(out_path),
        gr.update(visible=False),
        None,
    )
    progress(1.0, desc="완료")


def _review_pages() -> list[PageResult]:
    res = _LAST_REVIEW.get("result")
    return [p for p in res.pages if p.needs_review and not p.is_blank] if res else []


def _review_btn_update():
    """처리 직후 '검토 필요 쪽만 다시 읽기' 버튼 — 쪽 수와 예상 요금을 미리 보여 준다."""
    n = len(_review_pages())
    if not n or not claude_vision.is_available():
        return gr.update(visible=False)
    return gr.update(visible=True,
                     value=f"검토 필요 {n}쪽만 {claude_vision.provider_label()}으로 다시 읽기 "
                           f"(약 ${n * VISION_COST_PER_PAGE:.2f})")


def _render_page(file_path: Path, page_num: int):
    if detector.detect(file_path) == "pdf":
        return next(pdf_splitter.iter_pdf_pages(
            file_path, dpi=config.get_default_dpi(), first_page=page_num, last_page=page_num))
    return pdf_splitter.load_image(file_path)[page_num - 1]


def reread_review_pages(file_obj):
    """마지막 처리에서 '검토 필요'로 남은 쪽만 Vision 으로 다시 읽어 결과 파일을 새로 저장한다.
    사용자가 쪽 수·예상 요금을 보고 누른 것이라 문서당 상한(_VisionBudget)은 적용하지 않는다."""
    file_obj = _first_file(file_obj)
    st = dict(_LAST_REVIEW)   # 다시 읽는 동안 다른 처리가 바꿔도 이 실행은 처음 상태로 끝낸다
    if not st or file_obj is None or Path(file_obj.name) != Path(st["file"]):
        return "⚠ 다시 읽을 결과가 없습니다 — 이 파일을 먼저 전체 처리하세요.", gr.update(), None, gr.update(visible=False)
    if not claude_vision.is_available():
        return "⚠ Vision 엔진 키가 없거나 결제 오류로 멈춘 상태입니다.", gr.update(), None, gr.update(visible=False)

    file_path, result, lang = Path(st["file"]), st["result"], st["lang"]
    logs, fixed = [], 0
    for i, page in enumerate(result.pages):
        if not page.needs_review or page.is_blank:
            continue
        try:
            ocr = claude_vision.run(_render_page(file_path, page.page_num), lang_hint=lang)
        except Exception as e:     # 결제 오류 등 — 그 쪽은 그대로 두고 알린다
            logs.append(f"  p.{page.page_num}: 다시 읽기 실패 ({e})")
            if not claude_vision.is_available():
                break
            continue
        result.pages[i] = _finalize(ocr, page.page_num, page.figures, False, 0)
        fixed += 1

    content = [p for p in result.pages if not p.is_blank]
    tmp_dir = Path(tempfile.mkdtemp(prefix="ocr_review_"))
    text = md = None
    if st["cleanup"] and content:   # 전체 처리와 같은 정제(_refine) — 예전엔 이 경로만 차례 처리·문서 정보가 빠졌다
        refine = _refine(result.pages, st["front_matter"], st["out_fmt"], logs,
                         {"name": file_path.name, "pages": result.total_pages})
        try:
            while True:
                next(refine)
        except StopIteration as stop:
            text, md = stop.value[:2]
        proof = _proofread(file_path, result.pages, (text, md), logs, st.get("proof_reads"))
        try:
            while True:
                next(proof)
        except StopIteration as stop:
            text, md = stop.value[0]
    out_path = (writer.write_plain(file_path, text, tmp_dir, st["out_fmt"]) if text
                else writer.write(result, tmp_dir, st["out_fmt"]))     # 정제본이 없으면 쪽 단위 서식으로
    results_path = _publish_to_results(out_path, file_path.stem)
    if st.get("md_pair"):
        _place_md_pair(results_path, _md_pair_source(file_path, result, tmp_dir, md if text else None), logs)
    if st.get("page_meta") is not None:
        # 다시 읽은 쪽(유료)을 담은 쪽 원문 파일을 새 결과 이름으로 — 후처리를 다시 돌려도 그 글자가 남게.
        # 교정본은 다시 만들 수 없는 쪽(유료 교정을 켠 실행·옛 복구본 쪽)만 남긴다
        keep = st["page_meta"].get("options", {}).get("llm_correct")
        _save_page_file(file_path.stem,
                        [p if keep or p.engine == OCREngine.RESTORED else replace(p, corrected_text="")
                         for p in result.pages],
                        st["page_meta"], logs, storage_manager.page_file_path(results_path))

    vision_count = sum(1 for p in result.pages
                       if p.engine in (OCREngine.GEMINI, OCREngine.CLAUDE_VISION, OCREngine.OLLAMA))
    try:
        storage_manager.record(
            original_name=file_path.name, result_path=results_path, upload_path=None,
            pages_total=st["total"], pages_ocr=len(content),
            pages_blank=len(result.pages) - len(content), vision_pages=vision_count,
            engine_mode="rapidocr_first+review", file_size_bytes=file_path.stat().st_size,
            output_path=results_path, clean_note="")
    except Exception as e:
        logs.append(f"  ⚠ 이력 보관소 저장 실패: {e}")

    left = len(_review_pages())
    if not left:
        _LAST_REVIEW.clear()
    status = "\n".join([f"✅ 검토 필요 쪽 다시 읽기: {fixed}쪽 교체 · 남은 검토 필요 {left}쪽",
                        f"   📁 저장 위치: {results_path}", *logs[-5:]])
    return status, _build_preview(result), _result_files(results_path), _review_btn_update()


# ══════════════════════════════════════════════════════════════════════════════
# Gradio UI
# ══════════════════════════════════════════════════════════════════════════════

def build_ui() -> gr.Blocks:
    cfg     = config.load()
    has_key = _engine_ok(fresh=True)   # 활성 provider(Gemini/Claude/Ollama) 기준

    with gr.Blocks(title="OCR 텍스트추출 도구", fill_width=True) as demo:

        images_state = gr.State(None)
        # API 키는 화면에서 받지 않는다(환경변수 전용). 처리 함수의 인자 순서를
        # 유지하기 위해 빈 값을 넘기는 자리만 남긴다.
        api_key_input = gr.State("")

        header_html = gr.HTML(_header_html())

        with gr.Tabs():

            # ══════════════════════════════════════════════════════════════════
            # 탭 1: 처리하기 — 1 파일 → 2 방식 → 3 실행 → 4 결과
            # ══════════════════════════════════════════════════════════════════
            with gr.Tab("① 처리하기"):
                with gr.Row(equal_height=False):
                    with gr.Column(scale=4, min_width=320):

                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(1, "파일 선택",
                                    "처리할 PDF나 이미지를 올리세요. 여러 개를 끌어다 놓으면 "
                                    "「전체 처리」 때 올린 순서대로 하나씩 처리합니다."))
                            file_input = gr.File(
                                show_label=False,
                                file_types=[".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif"],
                                file_count="multiple",
                                height=150,
                            )
                            file_info = gr.HTML(_file_info_html(None))

                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(3, "실행",
                                    f"처음이라면 앞 {PREVIEW_PAGES}쪽 미리보기로 품질을 먼저 확인하세요. "
                                    "디지털 PDF는 바로 전체 처리해도 됩니다."))
                            with gr.Row():
                                preview_btn = gr.Button(f"앞 {PREVIEW_PAGES}쪽 미리보기",
                                                        variant="secondary", size="lg")
                                run_btn = gr.Button("전체 처리", variant="primary", size="lg")
                            stop_btn = gr.Button("처리 중단", variant="stop", size="sm", visible=False)

                    with gr.Column(scale=4, min_width=320):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(2, "처리 방식",
                                    "스캔본을 읽는 순서와 교정 여부를 고릅니다. "
                                    "디지털 PDF는 OCR 없이 바로 추출하므로 읽는 방식은 쓰이지 않습니다."))
                            vision_first = gr.Radio(
                                label="읽는 방식",
                                choices=_vision_choices(),
                                value="Vision 우선" if has_key else "RapidOCR 우선",
                            )
                            vision_first_note = gr.HTML(
                                _vision_mode_note("Vision 우선" if has_key else "RapidOCR 우선"))
                            cleanup_chk = gr.Checkbox(
                                label="문장 정제 — 쪽번호·머리글 제거, 띄어쓰기·맞춤법 교정, 문단 복원",
                                value=bool(cfg.get("enable_cleanup", True)),
                                info=_cleanup_info(),
                            )
                            front_matter_chk = gr.Checkbox(
                                label="표지·판권·차례 같은 앞뒤 부속물도 삭제",
                                value=bool(config.get("remove_front_matter", False)),
                                info="문장 정제가 켜져 있을 때만 동작합니다. 끄면(기본) 부속물을 그대로 둡니다.",
                            )
                            enrich_chk = gr.Checkbox(
                                label="표·도식 보강 — 표·도식이 있는 쪽을 Antigravity 로 다시 받아 바꿔 넣기 (구글 전송·구독 한도)",
                                value=False,
                                info="전체 처리 끝에 이어서 합니다. 표·도식이 감지된 쪽의 그림 전체(본문 포함)가 구글로 "
                                     "전송됩니다. Antigravity 앱이 켜져 있어야 합니다. 저장 형식이 md 일 때만 "
                                     "동작하고, 끝나면 전송한 쪽 수를 알려 줍니다. ② 일괄 처리에는 적용되지 않습니다.",
                            )
                            fmt_input = gr.Radio(label="저장 형식", choices=_FMT_CHOICES,
                                                 value=cfg.get("default_format", "txt"))
                            with gr.Accordion("고급 설정 — 보통은 그대로 두세요", open=False):
                                with gr.Row():
                                    lang_input = gr.Dropdown(
                                        label="OCR 언어",
                                        choices=["kor+eng", "kor", "eng", "kor+eng+chi_sim"],
                                        value=cfg.get("default_lang", "kor+eng"),
                                    )
                                no_preprocess = gr.Checkbox(label="이미지 전처리 끄기", value=False)
                                no_fallback   = gr.Checkbox(label="흐린 쪽 자동 재인식(폴백) 끄기",
                                                            value=False)
                                no_figure     = gr.Checkbox(label="그림·표 감지 끄기", value=False)
                                margin_filter_chk = gr.Checkbox(
                                    label="위아래 여백(머리글·바닥글·쪽번호) 잘라내고 읽기",
                                    value=bool(cfg.get("enable_margin_filter", False)),
                                )
                                with gr.Row():
                                    margin_top_sld = gr.Slider(
                                        label="위 여백 비율", minimum=0.0, maximum=0.5, step=0.01,
                                        value=float(cfg.get("margin_top_ratio", 0.06)),
                                    )
                                    margin_bottom_sld = gr.Slider(
                                        label="아래 여백 비율", minimum=0.0, maximum=0.5, step=0.01,
                                        value=float(cfg.get("margin_bottom_ratio", 0.06)),
                                    )
                                llm_correct = gr.Checkbox(
                                    label="쪽마다 한 번 더 교정 (L3 · Anthropic Claude Haiku)",
                                    value=False,   # 기본 OFF — 켜 두면 엔진과 별개로 쪽마다 Claude 유료 호출(2026-10-03)
                                    info="환경변수 ANTHROPIC_API_KEY 필요 · A4 1쪽 약 $0.0004. "
                                         "선택한 엔진과 별도로 Claude 요금이 듭니다. 결과 분량이 원문과 크게 다르면 원문을 유지합니다.",
                                )
                                llm_budget = gr.Slider(label="L3 최대 호출 횟수 (0 = 제한 없음)",
                                                       minimum=0, maximum=200, step=10, value=0)

                    with gr.Column(scale=5, min_width=380):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(4, "결과",
                                    "진행 상황과 추출된 본문이 여기에 나타납니다."))
                            progress_bar = gr.HTML(value=_progress_html(0, 0, "파일을 기다리는 중"))
                            status_out = gr.Textbox(
                                label="진행 기록", lines=3, interactive=False,
                                elem_classes="step-log",
                                placeholder="처리를 시작하면 단계별 기록이 표시됩니다.")
                            continue_html = gr.HTML(visible=False)
                            with gr.Row(visible=False) as continue_row:
                                continue_btn  = gr.Button("나머지 쪽 계속 처리", variant="primary")
                                save_only_btn = gr.Button("미리보기까지만 저장", variant="secondary")
                            review_btn = gr.Button(visible=False, variant="secondary")
                            preview_out = gr.Textbox(
                                label="본문 미리보기 (앞 4,000자)",
                                lines=8, interactive=False,
                                placeholder="처리가 끝나면 추출된 본문 앞부분이 여기에 표시됩니다.")
                            download_out = gr.File(label="결과 파일", height=90,
                                                   file_count="multiple")
                            gr.HTML(_results_location_html())
                            open_folder_btn = gr.Button("결과 폴더 열기", variant="secondary", size="sm")
                            folder_msg = gr.Markdown("")

            # ══════════════════════════════════════════════════════════════════
            # 탭 2: 일괄 처리 — 하위 탭 [처리]·[교정], 각각 왼쪽→오른쪽 흐름(intent 2026-10-24)
            # ══════════════════════════════════════════════════════════════════
            with gr.Tab("② 일괄 처리") as batch_tab:
                with gr.Tabs():
                    with gr.Tab("처리"):
                        with gr.Row(equal_height=False):
                            with gr.Column(scale=3, min_width=280, elem_classes="step-card"):
                                gr.HTML(_step_head(1, "처리 방식",
                                        "파일 종류를 보고 자동으로 처리합니다. 로컬 전용이라 API 요금이 생기지 않습니다."))
                                # 일괄은 로컬 전용 — 비용 우선 고정(2026-10-15) + API 다시 읽기 끔(batch_runner.submit, 2026-10-18)
                                batch_vision_first = gr.State(BATCH_MODE)
                                batch_vision_note = gr.HTML(_batch_mode_note())
                                batch_cleanup_chk = gr.Checkbox(
                                    label="문장 정제 — 쪽번호·머리글 제거, 띄어쓰기·맞춤법 교정, 문단 복원",
                                    value=bool(cfg.get("enable_cleanup", True)),
                                    info=_cleanup_info(),
                                )
                                batch_front_matter_chk = gr.Checkbox(
                                    label="표지·판권·차례 같은 앞뒤 부속물도 삭제",
                                    value=bool(config.get("remove_front_matter", False)),
                                    info="문장 정제가 켜져 있을 때만 동작합니다. 차례·판권(간기)을 규칙으로 지웁니다.",
                                )
                                batch_fmt = gr.Radio(label="저장 형식", choices=_FMT_CHOICES,
                                                     value=cfg.get("default_format", "txt"))

                            with gr.Column(scale=4, min_width=320, elem_classes="step-card"):
                                gr.HTML(_step_head(2, "파일 고르기",
                                        "입력 폴더의 파일을 골라 대기열에 넣습니다. 검색·필터로 좁혀도 고른 것은 유지됩니다."))
                                with gr.Row():
                                    batch_dir = gr.Textbox(show_label=False, scale=5,
                                                           value=config.get("batch_input_dir") or str(batch_runner.INPUT_DIR),
                                                           placeholder="입력 폴더 경로 — 직접 입력 후 Enter")
                                    batch_dir_btn = gr.Button("폴더 선택…", size="sm", scale=1)
                                with gr.Row():
                                    batch_search = gr.Textbox(show_label=False, scale=3, placeholder="이름 검색")
                                    batch_filter = gr.Radio(show_label=False, scale=3, choices=["전체", "미처리", "완료"],
                                                            value="전체", container=False)
                                batch_sel_note = gr.HTML(_batch_sel_html([], []))
                                with gr.Row():
                                    batch_run_btn = gr.Button("선택 파일 일괄 처리 ▶", variant="primary", scale=2)
                                    batch_pick_btn = gr.Button("미처리 모두 선택", size="sm")
                                    batch_none_btn = gr.Button("선택 해제", size="sm")
                                    batch_refresh_btn = gr.Button("새로고침", size="sm")
                                batch_note = gr.HTML("")
                                batch_list = gr.CheckboxGroup(show_label=False, choices=[], value=[], interactive=True,
                                                              elem_classes="batch-list")
                                batch_rows = gr.State([])   # 폴더 전체 목록 — 검색·필터는 이것을 좁혀 보여 준다
                                batch_sel = gr.State([])    # 고른 파일 이름 — 검색으로 숨겨도 유지

                            with gr.Column(scale=4, min_width=320, elem_classes="step-card"):
                                gr.HTML(_step_head(3, "대기열",
                                        "항목을 체크하고 아래 버튼으로 순서를 바꾸거나 취소합니다. "
                                        "결과는 02_결과 폴더에 저장되고 ④ 처리 기록에도 남습니다."))
                                with gr.Row():
                                    queue_front_btn = gr.Button("맨 앞으로", size="sm")
                                    queue_up_btn = gr.Button("▲ 위로", size="sm")
                                    queue_down_btn = gr.Button("▼ 아래로", size="sm")
                                    queue_cancel_btn = gr.Button("선택 취소", size="sm")
                                    queue_retry_btn = gr.Button("다시 시도", size="sm")
                                queue_note = gr.HTML("")
                                # 상태는 목록 하나로 — 진행·결과가 목록 줄에 붙는다(예전엔 아래 표에 같은 파일이 또 나왔다)
                                batch_status = gr.HTML(batch_runner.summary_html())
                                queue_pick = gr.CheckboxGroup(show_label=False, choices=batch_runner.queue_choices(),
                                                              value=[], elem_classes=["batch-list", "queue-list"])
                                queue_sig = gr.State(batch_runner.queue_choices())   # 바뀔 때만 목록을 다시 그린다
                                with gr.Row():
                                    batch_stop_btn = gr.Button("대기열 전체 중단 ■", variant="stop", size="sm")
                                    batch_clear_btn = gr.Button("끝난 항목 지우기", size="sm")
                                gr.HTML(_step_head(4, "표·도식 보강 — Antigravity(구독)",
                                        "처리가 끝난 결과에서 표·도식이 있는 쪽만 켜 둔 Antigravity 앱으로 다시 받아, 표는 칸 구조대로·"
                                        "도식은 Mermaid 흐름도로 제자리에 넣습니다(본문 글은 그대로). 그 쪽의 그림 전체(본문 포함)가 구글로 전송됩니다"
                                        "(따로 내는 요금 없음, 구독 한도 안). 화면을 닫아도 계속 돌고, 이상한 응답은 넣지 않습니다."))
                                gr.HTML("<b>대상 폴더</b> — 보강할 결과(.md)가 있는 곳")
                                with gr.Row():
                                    enrich_dir = gr.Textbox(show_label=False, scale=5,
                                                            value=lambda: config.get("enrich_dir") or str(RESULTS_DIR),
                                                            placeholder="결과 폴더 경로 — 직접 입력 후 Enter")
                                    enrich_dir_btn = gr.Button("폴더 선택…", size="sm", scale=1)
                                gr.HTML("<b>저장 폴더</b> — 비워 두면 대상 파일에 바로 넣습니다(원본은 _백업 에 보관)")
                                with gr.Row():
                                    enrich_out = gr.Textbox(show_label=False, scale=5,
                                                            value=lambda: config.get("enrich_out_dir") or "",
                                                            placeholder="비움 = 대상 파일에 바로 반영")
                                    enrich_out_btn = gr.Button("폴더 선택…", size="sm", scale=1)
                                enrich_model = gr.Dropdown(label="모델", choices=[(v, k) for k, v in agy_enrich.MODELS.items()],
                                                           value=lambda: config.get("enrich_model"), interactive=True)
                                with gr.Row():
                                    enrich_run_btn = gr.Button("보강 실행 ▶", variant="primary", scale=2)
                                    enrich_pause_btn = gr.Button("일시 멈춤", size="sm", interactive=False)
                                    enrich_resume_btn = gr.Button("이어서 하기", size="sm", interactive=False)
                                    enrich_stop_btn = gr.Button("중지 ■", variant="stop", size="sm", interactive=False)
                                enrich_status = gr.HTML("")
                                enrich_sig = gr.State("")       # 바뀔 때만 다시 그린다
                                with gr.Row():
                                    enrich_pick_btn = gr.Button("보강 안 한 것 모두 선택", size="sm")
                                    enrich_none_btn = gr.Button("선택 해제", size="sm")
                                    enrich_refresh_btn = gr.Button("새로고침", size="sm")
                                enrich_note = gr.HTML("")
                                enrich_list = gr.CheckboxGroup(show_label=False, choices=[], value=[],
                                                               elem_classes=["batch-list", "queue-list"])

                    with gr.Tab("교정"):
                        with gr.Row(equal_height=False):
                            with gr.Column(scale=6, min_width=420, elem_classes="step-card"):
                                gr.HTML(_step_head(1, "의심 목록",
                                        "자동으로 고치지 않은 '틀렸을 수 있는 말'입니다(본문은 그대로). 맞는 것만 '등록'에 체크하고, "
                                        "제안이 틀리면 '고칠 말'을 직접 고친 뒤 등록하세요. 등록한 말은 다음 처리·다시 교정부터 자동으로 고칩니다."))
                                suspect_book = gr.Dropdown(show_label=False, choices=[], value=None,
                                                           info="책을 고르세요 — 일괄 처리나 다시 교정을 하면 목록이 생깁니다")
                                with gr.Row():
                                    suspect_add_btn = gr.Button("선택 항목 사전 등록", variant="primary")
                                suspect_note = gr.HTML("")
                                suspect_table = gr.Dataframe(
                                    headers=["등록", "틀린 말", "고칠 말", "바뀔 곳", "문맥"],
                                    datatype=["bool", "str", "str", "number", "str"],
                                    type="array", interactive=True, static_columns=[1, 3, 4],
                                    column_widths=["8%", "14%", "14%", "10%", "54%"], wrap=True, max_height=480)

                            with gr.Column(scale=4, min_width=320, elem_classes="step-card"):
                                gr.HTML(_step_head(2, "결과 파일 다시 교정",
                                        "왼쪽에서 등록한 오타를 결과 txt 에 반영합니다(오타 사전·등록한 오타·붙은 낱말 띄어쓰기). "
                                        "원본은 _백업 폴더에 보관하고 같은 이름으로 덮어씁니다. 의심 목록도 새로 만듭니다."))
                                with gr.Row():
                                    reclean_run_btn = gr.Button("선택 파일 다시 교정 ▶", variant="primary", scale=2)
                                    reclean_all_btn = gr.Button("전체 선택", size="sm")
                                    reclean_refresh_btn = gr.Button("새로고침", size="sm")
                                reclean_note = gr.HTML("")
                                reclean_list = gr.CheckboxGroup(show_label=False, choices=[], value=[],
                                                                elem_classes="batch-list")
                                gr.HTML(_step_head(3, "NotebookLM용 MD 다시 만들기",
                                        "예전에 처리한 결과에 새 구조(장·절 제목·쪽 표지 [p.N]·문서 정보·큰 책 나누기)를 입힙니다. "
                                        "본문 글자는 그대로이고 OCR·API 를 다시 쓰지 않습니다. 원본은 _백업 폴더에 보관합니다. "
                                        "'쪽 표지 없음'은 정제 전 원문 사본이 없어 쪽번호만 못 넣는 결과입니다."))
                                with gr.Row():
                                    remake_run_btn = gr.Button("선택 결과 다시 만들기 ▶", variant="primary", scale=2)
                                    remake_all_btn = gr.Button("전체 선택", size="sm")
                                    remake_refresh_btn = gr.Button("새로고침", size="sm")
                                remake_note = gr.HTML("")
                                remake_list = gr.CheckboxGroup(show_label=False, choices=[], value=[],
                                                               elem_classes="batch-list")
                batch_timer = gr.Timer(3)

            # ══════════════════════════════════════════════════════════════════
            # 탭 3: 엔진 · API 키 — 키는 환경변수로만 적용(화면 입력 없음)
            # ══════════════════════════════════════════════════════════════════
            with gr.Tab("③ 엔진 · API 키") as engine_tab:
                with gr.Row(equal_height=False):
                    with gr.Column(scale=4, min_width=320):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(None, "사용할 엔진",
                                    "스캔본을 읽을 AI 엔진입니다. 바꾸면 바로 저장되고 다음 처리부터 적용됩니다."))
                            provider_radio = gr.Radio(
                                show_label=False,
                                choices=_PROVIDER_CHOICES,
                                value=claude_vision.provider_name(),
                            )
                            provider_msg = gr.Markdown("")
                        with gr.Accordion("기본 설정 (다음 실행부터 적용)", open=False):
                            cfg_lang = gr.Dropdown(
                                label="기본 OCR 언어",
                                choices=["kor+eng", "kor", "eng"],
                                value=cfg.get("default_lang", "kor+eng"),
                            )
                            cfg_fmt = gr.Radio(
                                label="기본 저장 형식",
                                choices=["txt", "md", "txt+md"],
                                value=cfg.get("default_format", "txt"),
                            )
                            cfg_fallback = gr.Checkbox(
                                label="흐린 쪽(신뢰도 70% 미만) 자동 재인식",
                                value=cfg.get("auto_fallback", True),
                            )
                            cfg_dpi = gr.Radio(
                                label="PDF 변환 해상도 (DPI) — 낮을수록 빠르고 가벼움",
                                choices=[150, 200, 300],
                                value=cfg.get("default_dpi", 200),
                                info="Vision은 내부에서 축소하므로 200 권장. 책 스캔은 150도 충분합니다.",
                            )
                            cfg_margin_filter = gr.Checkbox(
                                label="여백 잘라내기 기본으로 켜기",
                                value=bool(cfg.get("enable_margin_filter", False)),
                            )
                            with gr.Row():
                                cfg_margin_top = gr.Slider(
                                    label="기본 위 여백 비율", minimum=0.0, maximum=0.5, step=0.01,
                                    value=float(cfg.get("margin_top_ratio", 0.06)),
                                )
                                cfg_margin_bottom = gr.Slider(
                                    label="기본 아래 여백 비율", minimum=0.0, maximum=0.5, step=0.01,
                                    value=float(cfg.get("margin_bottom_ratio", 0.06)),
                                )
                            save_cfg_btn = gr.Button("기본 설정 저장", variant="secondary")
                            save_cfg_msg = gr.Markdown("")

                    with gr.Column(scale=4, min_width=320):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(None, "API 키 적용 방법",
                                    "키는 화면에 입력하지 않습니다. Windows 환경변수에 등록하면 "
                                    "프로그램이 시작할 때 자동으로 읽습니다."))
                            engine_guide = gr.HTML(_engine_guide_html())
                            recheck_btn = gr.Button("연결 상태 다시 확인", variant="secondary", size="sm")
                            billing_html = gr.HTML(_billing_html())

                    with gr.Column(scale=5, min_width=380):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(None, "API 사용량",
                                    "이 프로그램이 호출한 토큰으로 계산한 추정치입니다."))
                            usage_display = gr.Textbox(
                                show_label=False,
                                value=usage_tracker.format_summary(),
                                lines=8,
                                interactive=False,
                                elem_classes="step-log",
                            )
                            with gr.Row():
                                refresh_btn = gr.Button("새로고침", variant="secondary", size="sm")
                                reset_btn   = gr.Button("통계 초기화", variant="stop", size="sm")
                            reset_msg = gr.Markdown("")
                            gr.Markdown("**최근 호출 20건**")
                            history_display = gr.HTML(value=_usage_table_html())

            # ══════════════════════════════════════════════════════════════════
            # 탭 4: 처리 기록
            # ══════════════════════════════════════════════════════════════════
            with gr.Tab("④ 처리 기록") as records_tab:
                with gr.Row(equal_height=False):
                    with gr.Column(scale=7, min_width=480):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(None, "저장 현황",
                                    "처리한 결과는 02_결과 폴더에 저장되고, 이력과 사본은 내부 보관소에 남습니다."))
                            stats_html = gr.HTML(value=_storage_stats_html())
                            file_history = gr.HTML(value=_records_table_html())
                            refresh_files_btn = gr.Button("새로고침", variant="secondary", size="sm")

                    with gr.Column(scale=4, min_width=340):
                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(None, "기록 다시 받기",
                                    "목록에서 항목을 고른 뒤 결과나 원본을 다시 받습니다."))
                            pick_entry = gr.Dropdown(
                                label="처리 기록",
                                choices=_history_choices(),
                                value=None,
                            )
                            with gr.Row():
                                dl_type = gr.Radio(
                                    label="받을 파일",
                                    choices=["결과 파일 (텍스트)", "원본 파일"],
                                    value="결과 파일 (텍스트)",
                                )
                                dl_btn = gr.Button("다운로드", variant="primary")
                            dl_out = gr.File(label="다운로드 파일", file_count="multiple")
                            dl_msg = gr.Markdown("")

                        with gr.Column(elem_classes="step-card"):
                            gr.HTML(_step_head(None, "기록 삭제",
                                    "지울 기록에 체크한 뒤 삭제합니다. 여러 건을 한 번에 고를 수 있습니다."))
                            del_pick = gr.CheckboxGroup(show_label=False, choices=_history_choices(),
                                                        value=[], elem_classes=["batch-list", "record-pick"])
                            with gr.Row():
                                del_all_btn = gr.Button("전체 선택", size="sm")
                                del_none_btn = gr.Button("선택 해제", size="sm")
                            with gr.Row():
                                del_files_chk = gr.Checkbox(label="저장된 파일도 함께 삭제 (02_결과 포함)", value=False)
                                del_entry_btn = gr.Button("선택한 기록 삭제", variant="stop", size="sm")
                            del_msg = gr.Markdown("")

                        with gr.Accordion("보관 설정 · 전체 초기화", open=False):
                            with gr.Row():
                                save_orig_chk = gr.Checkbox(
                                    label="올린 원본 파일도 내부 보관소에 함께 저장",
                                    value=bool(config.get("save_original_files", False)),
                                )
                                save_storage_btn = gr.Button("보관 설정 저장", variant="secondary", size="sm")
                            storage_cfg_msg = gr.Markdown("")
                            with gr.Row():
                                clear_all_chk = gr.Checkbox(label="저장된 파일도 함께 삭제 (02_결과 포함)", value=False)
                                clear_all_btn = gr.Button("처리 기록 전체 삭제", variant="stop", size="sm")
                            clear_msg = gr.Markdown("")

        # ── 이벤트 바인딩 ─────────────────────────────────────────────────────

        # show_progress="hidden": Gradio 내장 진행률 오버레이는 이벤트의 '모든'
        # 출력 컴포넌트 위에 같은 바를 겹쳐 그린다 — 진행바·처리 상태·미리보기에
        # 동일한 바가 3개 뜨는 원인이었다. 이 도구는 progress_bar(HTML)로 직접
        # 그리므로 내장 오버레이는 끄고 각 블록이 제 내용을 보이게 한다.
        common_inputs  = [file_input, lang_input, fmt_input,
                          no_preprocess, no_fallback, no_figure,
                          llm_correct, llm_budget, api_key_input, vision_first,
                          cleanup_chk, front_matter_chk]
        common_outputs = [progress_bar, status_out, preview_out, download_out,
                          continue_html, images_state]

        # 마진 설정 실시간 업데이트 도우미
        def _update_margin_config(margin_filter, margin_top, margin_bottom):
            config.save({
                "enable_margin_filter": margin_filter,
                "margin_top_ratio": float(margin_top),
                "margin_bottom_ratio": float(margin_bottom)
            })

        # OCR 처리 이벤트
        prev_event = preview_btn.click(
            fn=_update_margin_config, inputs=[margin_filter_chk, margin_top_sld, margin_bottom_sld]
        ).then(
            fn=lambda: gr.update(visible=True), outputs=[stop_btn]
        ).then(fn=process_preview, inputs=common_inputs, outputs=common_outputs,
               show_progress="hidden")
        # '처리 중단'은 처리 단계 자체를 가리켜야 멈춘다 — 연쇄의 마지막 단계를 가리키면 처리는 끝까지 돈다
        prev_event.then(fn=lambda imgs: (gr.update(visible=imgs is not None), gr.update(visible=False)),
               inputs=[images_state], outputs=[continue_row, stop_btn])

        run_event = run_btn.click(
            fn=_update_margin_config, inputs=[margin_filter_chk, margin_top_sld, margin_bottom_sld]
        ).then(
            fn=lambda: gr.update(visible=True), outputs=[stop_btn]
        ).then(fn=process_full_or_queue, inputs=common_inputs + [enrich_chk], outputs=common_outputs,
               show_progress="hidden")
        run_event.then(fn=lambda _: (gr.update(visible=False), gr.update(visible=False)),
               inputs=[images_state], outputs=[continue_row, stop_btn]
        ).then(fn=_review_btn_update, outputs=[review_btn])

        cont_event = continue_btn.click(
            fn=lambda: gr.update(visible=True), outputs=[stop_btn]
        ).then(fn=process_continue, inputs=common_inputs + [images_state, enrich_chk],
               outputs=common_outputs,  # common_inputs에 이미 vision_first 포함
               show_progress="hidden")
        cont_event.then(fn=lambda _: (gr.update(visible=False), gr.update(visible=False)),
               inputs=[images_state], outputs=[continue_row, stop_btn]
        ).then(fn=_review_btn_update, outputs=[review_btn])

        review_btn.click(fn=lambda: gr.update(interactive=False, value="다시 읽는 중…"),
                         outputs=[review_btn]
        ).then(fn=reread_review_pages, inputs=[file_input],
               outputs=[status_out, preview_out, download_out, review_btn], show_progress="hidden"
        ).then(fn=lambda: gr.update(interactive=True), outputs=[review_btn])

        stop_btn.click(fn=lambda: gr.update(visible=False), outputs=[stop_btn],
                       cancels=[prev_event, run_event, cont_event])
        save_only_btn.click(
            fn=lambda: (gr.update(visible=False), gr.update(visible=False)),
            outputs=[continue_html, continue_row])
        file_input.change(
            fn=lambda f: (
                _progress_html(0, 0, "준비됨" if f else "파일을 기다리는 중"),
                "", "", None, gr.update(visible=False), None,
            ),
            inputs=[file_input], outputs=common_outputs,
        ).then(fn=lambda _: (gr.update(visible=False), gr.update(visible=False), gr.update(visible=False)),
               inputs=[images_state], outputs=[continue_row, stop_btn, review_btn]
        ).then(fn=_file_info_html, inputs=[file_input], outputs=[file_info])

        # 읽는 방식 변경 시 안내 업데이트
        vision_first.change(fn=_vision_mode_note, inputs=[vision_first],
                            outputs=[vision_first_note])

        open_folder_btn.click(fn=_open_results_folder, outputs=[folder_msg])

        # ② 일괄 처리 — 파일 고르기 (검색·필터는 batch_rows 를 좁혀 보여 주고, 고른 것은 batch_sel 에 유지)
        def _batch_load(folder: str, query: str, status: str, sel, select_new: bool = False):
            folder = Path((folder or "").strip() or batch_runner.INPUT_DIR)
            rows = [{"name": r["name"], "pages": r["pages"], "status": r["status"],
                     "label": batch_runner.choice_label(r)}
                    for r in batch_runner.list_inputs(RESULTS_DIR, folder)]
            if not folder.is_dir():
                note = f'<div class="note info">{folder} 폴더가 없습니다. 경로를 확인하거나 <b>폴더 선택…</b>을 누르세요.</div>'
            elif not rows:
                note = (f'<div class="note info">{folder} 폴더에 처리할 파일이 없습니다.'
                        ' PDF·이미지를 넣은 뒤 <b>새로고침</b>을 누르세요.</div>')
            else:
                todo = sum(r["status"] == "미처리" for r in rows)
                note = f"<div>파일 {len(rows)}개 · 미처리 {todo}개</div>"
            names = {r["name"] for r in rows}
            sel = [n for n in (sel or []) if n in names]
            if select_new:
                sel = [r["name"] for r in rows if r["status"] == "미처리"]
            return note, _batch_shown(rows, query, status, sel), rows, sel, _batch_sel_html(rows, sel)

        def _batch_shown(rows, query, status, sel):
            vis = _batch_visible(rows, query, status)
            return gr.update(choices=[(r["label"], r["name"]) for r in vis],
                             value=[r["name"] for r in vis if r["name"] in set(sel)])

        def _batch_pick(rows, sel, evt: gr.SelectData):
            # 누른 한 항목만 더하거나 뺀다 — 목록 전체 값을 읽으면, 빨리 누르고 바로 검색할 때
            # 검색으로 바뀐 목록을 읽어 앞서 고른 것이 빠졌다
            keep = set(sel or [])
            (keep.add if evt.selected else keep.discard)(evt.value)
            sel = [r["name"] for r in rows if r["name"] in keep]
            return sel, _batch_sel_html(rows, sel)

        def _batch_pick_new(folder: str, query: str, status: str, sel):
            # 목록을 직접 다시 읽는다 — 탭을 연 직후 목록이 아직 불러와지는 중에 누르면 화면이 가진
            # batch_rows 는 빈 목록이라 아무것도 고르지 못했다(파일 534개는 첫 로딩이 몇 분)
            note, _, rows, sel, _ = _batch_load(folder, query, status, sel)
            keep = set(sel) | {r["name"] for r in _batch_visible(rows, query, status) if r["status"] == "미처리"}
            sel = [r["name"] for r in rows if r["name"] in keep]
            return note, _batch_shown(rows, query, status, sel), rows, sel, _batch_sel_html(rows, sel)

        def _batch_set_dir(folder: str, query: str, status: str):
            folder = (folder or "").strip()
            # 기본 폴더면 빈 값으로 저장 — config.json 은 PC 간에 공유되므로 이 PC의 절대경로를 남기지 않는다
            is_default = not folder or Path(folder).resolve() == batch_runner.INPUT_DIR.resolve()
            config.save({"batch_input_dir": "" if is_default else folder})
            return folder, *_batch_load(folder, query, status, [])

        def _batch_pick_dir(current: str, query: str, status: str):
            return _batch_set_dir(_ask_dir("입력 폴더 선택", current), query, status)

        def _batch_submit(names, lang, fmt, no_pre, no_fb, no_fig, llm_c, llm_b, key, vf, cleanup, fm, folder,
                          query, status):
            if not names:
                return ("<div class='note info'>처리할 파일을 먼저 고르세요.</div>",
                        *_batch_load(folder, query, status, names))
            if key and key.strip():
                claude_vision.set_session_key(key)
            base = Path((folder or "").strip() or batch_runner.INPUT_DIR)
            n = batch_runner.submit([base / n for n in names],
                                    (lang, fmt, no_pre, no_fb, no_fig, llm_c, llm_b, key, BATCH_MODE),
                                    {"cleanup": cleanup, "front_matter": fm})
            return (f"<div class='note ok'>{n}개를 대기열에 넣었습니다.</div>",
                    *_batch_load(folder, query, status, []))

        batch_load_in = [batch_dir, batch_search, batch_filter, batch_sel]
        batch_load_out = [batch_note, batch_list, batch_rows, batch_sel, batch_sel_note]
        # 같은 줄(concurrency_id) — 목록 불러오기가 끝난 뒤에 '미처리 모두 선택'이 돈다.
        # 나중에 끝난 불러오기가 방금 고른 것을 예전 선택으로 덮어쓰지 않게
        batch_tab.select(fn=_batch_load, inputs=batch_load_in, outputs=batch_load_out, concurrency_id="batch_list")
        batch_refresh_btn.click(fn=_batch_load, inputs=batch_load_in, outputs=batch_load_out,
                                concurrency_id="batch_list")
        batch_dir_io = {"inputs": [batch_dir, batch_search, batch_filter], "outputs": [batch_dir, *batch_load_out]}
        batch_dir.submit(fn=_batch_set_dir, **batch_dir_io)
        batch_dir_btn.click(fn=_batch_pick_dir, **batch_dir_io)
        # always_last — 기본값(once)은 앞 요청이 끝나기 전의 입력을 버린다
        for ev in (batch_search.change, batch_filter.change):
            ev(fn=_batch_shown, inputs=[batch_rows, batch_search, batch_filter, batch_sel], outputs=[batch_list],
               trigger_mode="always_last")
        batch_list.select(fn=_batch_pick, inputs=[batch_rows, batch_sel], outputs=[batch_sel, batch_sel_note],
                          trigger_mode="multiple")   # 클릭마다 차례로 — 하나도 버리지 않는다
        batch_pick_btn.click(fn=_batch_pick_new, inputs=batch_load_in, outputs=batch_load_out,
                             concurrency_id="batch_list")
        batch_none_btn.click(fn=lambda rows: (gr.update(value=[]), [], _batch_sel_html(rows, [])),
                             inputs=[batch_rows], outputs=[batch_list, batch_sel, batch_sel_note])

        batch_tab.select(fn=_batch_mode_note, outputs=[batch_vision_note])   # 엔진·키 상태를 탭 열 때 다시 반영

        batch_inputs = [
            batch_sel,
            lang_input, batch_fmt, no_preprocess, no_fallback, no_figure,
            llm_correct, llm_budget, api_key_input,
            batch_vision_first,
            batch_cleanup_chk,
            batch_front_matter_chk,
            batch_dir, batch_search, batch_filter
        ]
        queue_io = {"inputs": [queue_pick], "outputs": [queue_pick, queue_sig, batch_status, queue_note]}
        batch_run_btn.click(fn=_batch_submit, inputs=batch_inputs, outputs=[queue_note, *batch_load_out]
                            ).then(fn=lambda sel: _queue_view(sel)[:3], inputs=[queue_pick],
                                   outputs=[queue_pick, queue_sig, batch_status])

        # ② 대기열 — 체크한 항목에 공통 버튼으로 조작 (intent 2026-10-24)
        def _queue_op(op, done_msg, none_msg):
            def run(sel):
                n = op(sel or [])
                note = (f"<div class='note ok'>{done_msg.format(n=n)}</div>" if n
                        else f"<div class='note info'>{none_msg}</div>")
                return _queue_view(sel, note)
            return run

        queue_front_btn.click(fn=_queue_op(batch_runner.to_front, "{n}개를 다음 차례로 올렸습니다.",
                                           "대기 중인 항목을 체크하세요."), **queue_io)
        queue_up_btn.click(fn=_queue_op(lambda s: batch_runner.move(s, -1), "한 칸 위로 옮겼습니다.",
                                        "더 올릴 대기 항목이 없습니다."), **queue_io)
        queue_down_btn.click(fn=_queue_op(lambda s: batch_runner.move(s, +1), "한 칸 아래로 옮겼습니다.",
                                          "더 내릴 대기 항목이 없습니다."), **queue_io)
        queue_cancel_btn.click(fn=_queue_op(batch_runner.cancel, "{n}개를 취소했습니다.",
                                            "대기·처리 중인 항목을 체크하세요."), **queue_io)
        queue_retry_btn.click(fn=_queue_op(batch_runner.retry, "{n}개를 대기열 끝에 다시 넣었습니다.",
                                           "실패·취소·중단된 항목을 체크하세요."), **queue_io)
        batch_stop_btn.click(fn=lambda sel: (batch_runner.stop(), _queue_view(sel))[1], **queue_io)
        batch_clear_btn.click(fn=lambda sel: (batch_runner.clear_finished(), _queue_view(sel))[1], **queue_io)

        def _queue_tick(sel, sig):
            # 목록이 그대로면 다시 그리지 않는다 — 체크하는 도중에 화면이 바뀌어 체크가 풀리지 않게
            if batch_runner.queue_choices() == sig:
                return gr.skip(), gr.skip(), batch_runner.summary_html()
            return _queue_view(sel)[:3]

        batch_timer.tick(fn=_queue_tick, inputs=[queue_pick, queue_sig],
                         outputs=[queue_pick, queue_sig, batch_status])

        # ④ 결과 파일 다시 교정 · 의심 목록 (intent 2026-10-17-로컬-맞춤법-자동교정)
        reclean_view_io = {"outputs": [reclean_list, suspect_book]}
        batch_tab.select(fn=_reclean_views, **reclean_view_io)
        reclean_refresh_btn.click(fn=_reclean_views, **reclean_view_io)
        reclean_all_btn.click(fn=lambda: gr.update(value=[p.name for p in reclean.list_results(RESULTS_DIR)]),
                              outputs=[reclean_list])
        reclean_run_btn.click(fn=_reclean_run, inputs=[reclean_list],
                              outputs=[reclean_note, suspect_book])
        _remake_view = lambda: gr.update(choices=_remake_choices(), value=[])     # noqa: E731
        batch_tab.select(fn=_remake_view, outputs=[remake_list])
        remake_refresh_btn.click(fn=_remake_view, outputs=[remake_list])
        remake_all_btn.click(fn=lambda: gr.update(value=[v for _, v in _remake_choices()]), outputs=[remake_list])
        remake_run_btn.click(fn=_remake_run, inputs=[remake_list], outputs=[remake_note])
        # 표·도식 보강 (intent 2026-12-12) — 폴더·모델을 골라 따로 도는 프로그램을 띄우고 멈춤·재개를 시킨다
        enrich_list_io = {"inputs": [enrich_dir], "outputs": [enrich_list, enrich_note]}
        batch_tab.select(fn=_enrich_list_update, **enrich_list_io)
        enrich_refresh_btn.click(fn=_enrich_list_update, **enrich_list_io)
        enrich_dir_io = {"inputs": [enrich_dir], "outputs": [enrich_dir, enrich_list, enrich_note]}
        enrich_dir.submit(fn=_enrich_set_dir, **enrich_dir_io)
        enrich_dir_btn.click(fn=lambda d: _enrich_set_dir(_ask_dir("보강할 결과 폴더 선택", d)), **enrich_dir_io)
        enrich_out.submit(fn=_enrich_set_out, inputs=[enrich_out], outputs=[enrich_out])
        enrich_out_btn.click(fn=lambda d: _enrich_set_out(_ask_dir("저장 폴더 선택", d)),
                             inputs=[enrich_out], outputs=[enrich_out])
        enrich_list.change(fn=_enrich_count, inputs=[enrich_dir, enrich_list], outputs=[enrich_note],
                           trigger_mode="always_last")
        enrich_pick_btn.click(fn=lambda d: gr.update(value=_enrich_unenriched(d)), inputs=[enrich_dir],
                              outputs=[enrich_list])
        enrich_none_btn.click(fn=lambda: gr.update(value=[]), outputs=[enrich_list])
        enrich_btns = [enrich_status, enrich_run_btn, enrich_pause_btn, enrich_resume_btn, enrich_stop_btn]
        enrich_run_btn.click(fn=_enrich_start, inputs=[enrich_dir, enrich_list, enrich_out, enrich_model],
                             outputs=enrich_btns)
        enrich_pause_btn.click(fn=lambda: _enrich_view(agy_enrich.pause()), outputs=enrich_btns)
        enrich_resume_btn.click(fn=lambda: _enrich_view(agy_enrich.resume()), outputs=enrich_btns)
        enrich_stop_btn.click(fn=lambda: _enrich_view(agy_enrich.stop()), outputs=enrich_btns)

        def _enrich_tick(sig):
            view = _enrich_view()
            now = view[0] + agy_enrich.phase()
            return (*(view if now != sig else [gr.skip()] * len(view)), now)

        batch_tab.select(fn=lambda: _enrich_view(), outputs=enrich_btns)
        batch_timer.tick(fn=_enrich_tick, inputs=[enrich_sig], outputs=[*enrich_btns, enrich_sig])
        suspect_book.change(fn=_suspect_rows, inputs=[suspect_book], outputs=[suspect_table, suspect_note])
        suspect_add_btn.click(fn=_suspect_register, inputs=[suspect_book, suspect_table],
                              outputs=[suspect_table, suspect_note])

        # 엔진 변경 — config.json 의 vision_provider 에 저장하고 관련 화면을 갱신
        def _engine_views():
            mode = "Vision 우선" if _engine_ok(fresh=True) else "RapidOCR 우선"
            return (_header_html(), _engine_guide_html(),
                    gr.update(choices=_vision_choices(), value=mode),
                    _vision_mode_note(mode),
                    # 키가 있다고 정제를 켜지 않는다 — 설정값만 따른다(키 연결 시 자동 ON → 요금 폭탄, 2026-10-15)
                    gr.update(value=config.get_enable_cleanup(), info=_cleanup_info()),
                    _billing_html())

        engine_outputs = [header_html, engine_guide, vision_first, vision_first_note,
                          cleanup_chk, billing_html]

        def _set_provider(p: str):
            config.save({"vision_provider": p})
            claude_vision.reset_client()
            return (*_engine_views(),
                    f"저장했습니다. 이제 **{claude_vision.provider_label()}** 엔진을 씁니다.")

        provider_radio.change(fn=_set_provider, inputs=[provider_radio],
                              outputs=engine_outputs + [provider_msg])
        recheck_btn.click(fn=_engine_views, outputs=engine_outputs)

        # 기본 설정 저장
        def _save_cfg(lang, fmt, fallback, dpi, margin_filter, margin_top, margin_bottom):
            config.save({"default_lang": lang, "default_format": fmt,
                         "auto_fallback": fallback, "default_dpi": int(dpi),
                         "enable_margin_filter": margin_filter,
                         "margin_top_ratio": float(margin_top),
                         "margin_bottom_ratio": float(margin_bottom)})
            return f"기본 설정을 저장했습니다. (DPI {int(dpi)})"

        save_cfg_btn.click(fn=_save_cfg,
                           inputs=[cfg_lang, cfg_fmt, cfg_fallback, cfg_dpi,
                                   cfg_margin_filter, cfg_margin_top, cfg_margin_bottom],
                           outputs=[save_cfg_msg])

        # 사용량 새로고침
        refresh_btn.click(
            fn=lambda: (usage_tracker.format_summary(), _usage_table_html()),
            outputs=[usage_display, history_display],
        )

        # 통계 초기화
        def _reset_stats():
            usage_tracker.reset()
            return (usage_tracker.format_summary(), _usage_table_html(),
                    "사용 통계를 초기화했습니다.")

        reset_btn.click(fn=_reset_stats,
                        outputs=[usage_display, history_display, reset_msg])

        # ── 처리 기록 이벤트 ──────────────────────────────────────────────────

        def _refresh_records():
            choices = _history_choices()
            return (_records_table_html(), _storage_stats_html(),
                    gr.update(choices=choices, value=None), gr.update(choices=choices, value=[]))

        records_outputs = [file_history, stats_html, pick_entry, del_pick]
        refresh_files_btn.click(fn=_refresh_records, outputs=records_outputs)

        # 화면은 가볍게 열고, 데이터는 사용자가 탭을 열 때 읽는다 — 표 값이 서버 기동 시
        # 한 번만 읽혀 오늘 처리한 기록·사용량이 보이지 않았다.
        # 페이지 열기 갱신(load·callable value)·숨은 탭 갱신은 금지 — ④ 탭 클릭 시 멈춤
        # (2026-09-27 실측). 탭 select 갱신은 표가 HTML 이라 안전(RETRO 오류 10 은 Dataframe).
        # 드롭다운 선택지는 보일 때(펼칠 때) 갱신한다
        engine_tab.select(fn=lambda: (usage_tracker.format_summary(), _usage_table_html()),
                          outputs=[usage_display, history_display])
        records_tab.select(fn=_refresh_records, outputs=records_outputs)
        pick_entry.focus(fn=lambda: gr.update(choices=_history_choices()), outputs=[pick_entry])

        # 체크한 기록 삭제
        def _del_entries(entry_ids, del_files: bool):
            if not entry_ids:
                return (*_refresh_records(), "삭제할 기록에 먼저 체크하세요.")
            done = sum(storage_manager.delete_entry(i, delete_files=del_files) for i in entry_ids)
            msg = f"기록 {done}건을 삭제했습니다" + (" (저장 파일 포함)." if del_files else ".")
            if done < len(entry_ids):
                msg += f" {len(entry_ids) - done}건은 이미 없어 건너뛰었습니다."
            return (*_refresh_records(), msg)

        del_entry_btn.click(
            fn=_del_entries,
            inputs=[del_pick, del_files_chk],
            outputs=records_outputs + [del_msg],
        )
        del_all_btn.click(fn=lambda: gr.update(value=[v for _, v in _history_choices()]), outputs=[del_pick])
        del_none_btn.click(fn=lambda: gr.update(value=[]), outputs=[del_pick])

        # 결과 파일 다운로드
        def _download_by_id(entry_id, dl_type_str: str):
            if not entry_id:
                return None, "받을 기록을 먼저 고르세요."
            history = storage_manager.load_history()
            entry = next((e for e in history if e["id"] == entry_id), None)
            if not entry:
                return None, "그 기록을 찾지 못했습니다. 새로고침 후 다시 고르세요."
            key = "result_path" if "결과" in dl_type_str else "upload_path"
            path = Path(entry.get(key, ""))
            if not entry.get(key) or not path.exists():
                kind = "결과" if "결과" in dl_type_str else "원본"
                return None, f"{kind} 파일이 남아 있지 않습니다. (삭제되었거나 보관하지 않음)"
            if key == "result_path":   # txt+md 로 저장한 기록은 .md 짝도 같이
                files = _result_files(path)
                if isinstance(files, list):
                    return files, f"준비됨: {path.name} + {Path(files[1]).name}"
            return str(path), f"준비됨: {path.name}"

        dl_btn.click(
            fn=_download_by_id,
            inputs=[pick_entry, dl_type],
            outputs=[dl_out, dl_msg],
        )

        # 보관 설정 저장 — 저장 경로는 화면에서 바꾸지 않는다(RETRO 오류 7)
        def _save_storage_cfg(save_orig: bool):
            config.save({"save_original_files": save_orig})
            return "보관 설정을 저장했습니다."

        save_storage_btn.click(
            fn=_save_storage_cfg,
            inputs=[save_orig_chk],
            outputs=[storage_cfg_msg],
        )

        # 전체 초기화
        def _clear_all(del_files: bool):
            count = storage_manager.clear_history(delete_files=del_files)
            msg = f"처리 기록 {count}건을 삭제했습니다" + (" (저장 파일 포함)." if del_files else ".")
            return (*_refresh_records(), msg)

        clear_all_btn.click(
            fn=_clear_all,
            inputs=[clear_all_chk],
            outputs=records_outputs + [clear_msg],
        )

    return demo


# ── UI 헬퍼 ──────────────────────────────────────────────────────────────────

def _build_preview(result: FileResult, max_chars: int = 4000) -> str:
    """
    FileResult의 corrected_text(전체 체인 처리 완료)로부터
    미리보기 텍스트를 조합.

    - 이미 process_full()이 적용된 텍스트를 재사용 (이중 처리 없음)
    - for_preview()로 구조 마커만 추가 제거
    - 페이지 구분은 빈 줄로 표현
    """
    parts: list[str] = []
    for page in result.pages:
        if page.is_blank:
            continue  # 빈 페이지는 미리보기에서 제외
        clean = postprocessor.for_preview(page.corrected_text)
        if clean.strip():
            parts.append(clean)

    text = "\n\n".join(parts)
    if len(text) > max_chars:
        return text[:max_chars] + "\n\n... (이하 생략)"
    return text


_PROVIDER_CHOICES = [
    ("Google Gemini — 클라우드 · 유료 · 가장 빠르고 정확", "gemini"),
    ("Anthropic Claude — 클라우드 · 유료", "claude"),
    ("로컬 Ollama — 이 PC에서 실행 · 무료 · 쪽당 수 분", "ollama"),
]

# provider → (config 키, 대표 환경변수, 키 발급처, 발급 URL)
_KEY_INFO = {
    "gemini": ("google_api_key", "GEMINI_API_KEY", "Google AI Studio",
               "https://aistudio.google.com/app/apikey"),
    "claude": ("anthropic_api_key", "ANTHROPIC_API_KEY", "Anthropic 콘솔",
               "https://console.anthropic.com/settings/keys"),
}


_OK_CACHE: list = [0.0, False]   # [확인 시각, 결과]


def _engine_ok(fresh: bool = False) -> bool:
    """화면 표시용 엔진 연결 여부. Ollama 는 확인에 최대 2초가 걸리므로
    한 번의 화면 갱신 안에서는 결과를 재사용한다(3초). 처리 경로는 이 캐시를 쓰지 않는다."""
    now = time.monotonic()
    if fresh or now - _OK_CACHE[0] > 3:
        _OK_CACHE[:] = [now, claude_vision.is_available()]
    return _OK_CACHE[1]


def _step_head(no: int | None, title: str, hint: str = "") -> str:
    num = f'<span class="step-no" aria-label="{no}단계">{no}</span>' if no else ""
    hint_html = f'<p class="step-hint">{hint}</p>' if hint else ""
    return (f'<div class="step-top"><div class="step-head">{num}'
            f'<span class="step-title">{title}</span></div>{hint_html}</div>')


def _key_state(cfg_key: str) -> tuple[str, str]:
    """(note 클래스, 문구). 키 값은 다루지 않고 출처만 표시한다."""
    src = config.key_source(cfg_key)
    usable = (config.has_google_api_key() if cfg_key == "google_api_key"
              else config.has_api_key())
    if src and not usable:
        return "err", "등록된 키의 형식이 올바르지 않습니다(같은 키가 두 번 붙어 있는 등). 값을 다시 확인하세요."
    if src == "config.json":
        return "warn", ("config.json 에 평문 키가 남아 있습니다. 아래 방법으로 환경변수에 등록한 뒤 "
                        "config.json 의 값을 비우세요.")
    if src:
        return "ok", f"연결됨 — 환경변수 <code>{html.escape(src)}</code> 에서 읽었습니다."
    return "err", "키가 없습니다. 아래 방법으로 환경변수에 등록하세요."


def _header_html() -> str:
    p, label = claude_vision.provider_name(), claude_vision.provider_label()
    ok = _engine_ok()
    chips = []
    if p == "ollama":
        chips.append(("ok", f"엔진 {label} · 연결됨") if ok else ("err", f"엔진 {label} · 미연결"))
    else:
        chips.append(("ok", f"엔진 {label} · 키 연결됨") if ok else ("err", f"엔진 {label} · API 키 없음"))
        if config.key_source(_KEY_INFO[p][0]) == "config.json":
            chips.append(("warn", "키가 config.json 에 평문 저장됨"))
    chips.append(("ok", "문장 정제 사용 가능") if text_cleaner.is_available()
                 else ("", "문장 정제 사용 불가"))
    chip_html = "".join(f'<span class="chip {c}">{t}</span>' for c, t in chips)
    return f"""
<div class="app-head">
  <div class="brand">
   <div class="brand-mark"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
     <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>
     <path d="M9 13h6M9 17h4"/></svg></div>
   <div>
    <div class="app-title">OCR 텍스트 추출</div>
    <div class="app-sub">스캔 PDF·이미지를 텍스트로 바꿉니다 · 결과는 02_결과 폴더에 저장</div>
   </div>
  </div>
  <div class="chips">{chip_html}</div>
</div>"""


def _vision_choices() -> list[tuple[str, str]]:
    """값("Vision 우선"/"RapidOCR 우선")은 처리 함수가 판별에 쓰므로 고정, 표시 문구만 엔진명 반영."""
    label = claude_vision.provider_label()
    return [
        (f"정확도 우선 — {label}가 먼저 읽고, 실패하면 로컬 엔진(RapidOCR)", "Vision 우선"),
        (f"비용 우선 — 로컬 고성능 엔진(RapidOCR 한글 v5)이 무료로 읽고, 신뢰도 낮은 쪽만 {label}", "RapidOCR 우선"),
    ]


def _batch_mode_note() -> str:
    """② 일괄 처리 안내 — 소스별 자동 처리와 유료 호출 범위."""
    label = claude_vision.provider_label()
    rows = [
        ("디지털 PDF·txt", "OCR 없이 내장 글자를 그대로 추출 — <b>무료</b>"),
        ("스캔 PDF·이미지", f"RapidOCR 한글 v5로만 읽기 — <b>무료</b>, {label} 다시 읽기 없음."
                           " 신뢰도 85% 미만 쪽은 <b>검토 필요</b>로 남김"),
        ("문장 정제", "켜면 내장 정제규칙으로 — <b>무료</b>, API 호출 없음"),
    ]
    body = "".join(f"<li><b>{k}</b> — {v}</li>" for k, v in rows)
    return (f'<div class="note info"><ul style="margin:0;padding-left:1.1em">{body}</ul>'
            '정확도 우선이나 <b>검토 필요 쪽만 다시 읽기</b>는 ① 처리하기에서 한 권씩 쓰세요.</div>')


def _vision_mode_note(mode) -> str:
    label = claude_vision.provider_label()
    ok = _engine_ok()
    local = claude_vision.provider_name() == "ollama"
    local_name = "로컬 엔진(RapidOCR 한글 v5)"
    if "Vision 우선" in str(mode):
        if not ok:
            return (f'<div class="note warn">{label} 연결이 없어 지금은 {local_name}으로만 읽습니다. '
                    '③ 엔진 · API 키 탭에서 연결 상태를 확인하세요.</div>')
        cost = "요금은 없지만 쪽당 수 분 걸립니다." if local else "쪽마다 API 요금이 듭니다."
        return (f'<div class="note info">{label}가 쪽마다 레이아웃을 이해하며 읽습니다. '
                f'한국어 정확도가 가장 높습니다. {cost}</div>')
    tail = (f"신뢰도 85% 미만 쪽만 {label}에 다시 맡깁니다(문서당 쪽수의 10%까지)." if ok
            else f"지금은 {label} 연결이 없어 재인식 없이 {local_name}만 씁니다.")
    return f'<div class="note info">{local_name}이 이 PC에서 무료로 읽고, {tail}</div>'


def _cleanup_info() -> str:
    if config.get_local_cleanup_engine() == "rules":
        local = "내장 정제규칙(무료·API 없음)"
    else:
        local = ("로컬 Ollama(exaone3.5) 무료·느림" if text_cleaner.is_available(local=True)
                 else "Ollama(exaone3.5) 미실행 — 정제 생략")
    return f"{local} · 읽는 방식·소스와 상관없이 같은 방법 · 전체 처리에만 적용됩니다."


def _file_info_html(f) -> str:
    if not f:
        return ('<div class="note">PDF, PNG, JPG, TIFF 파일을 올릴 수 있습니다.'
                ' 여러 개를 한꺼번에 끌어다 놓아도 됩니다.</div>')
    if isinstance(f, list) and len(f) > 1:
        names = "".join(f"<li>{html.escape(Path(getattr(x, 'name', x)).name)}</li>" for x in f)
        return (f'<div class="note info"><b>파일 {len(f)}개</b> — 「전체 처리」를 누르면 아래 순서대로'
                f' 하나씩 처리합니다. 미리보기는 첫 파일만 합니다.<ol style="margin:4px 0 0 18px">'
                f'{names}</ol></div>')
    if isinstance(f, list):
        f = f[0]
    path = Path(getattr(f, "name", f))
    name = html.escape(path.name)
    try:
        size_mb = path.stat().st_size / 1_048_576
    except OSError:
        size_mb = 0.0
    big = (f" 파일이 커서({size_mb:.0f}MB) 시간이 오래 걸릴 수 있습니다."
           if size_mb > WARN_SIZE_MB else "")
    if path.suffix.lower() != ".pdf":
        return f'<div class="note info"><b>{name}</b> — 이미지 파일이라 OCR로 읽습니다.{big}</div>'
    info = pdf_text_layer.analyze(path) if pdf_text_layer.is_available() else None
    if info and info.is_digital:
        bad = (f' 단, 글자가 깨진 {len(info.garbled_pages)}쪽은 2단계의 읽는 방식으로 다시 읽습니다.'
               if info.garbled_pages else ' 2단계의 읽는 방식은 쓰이지 않고 문장 정제만 적용됩니다.')
        if info.noisy_pages:
            bad += (f' 잡음·띄어쓰기 문제가 있는 {len(info.noisy_pages)}쪽은 문장 정제로 고쳐지니'
                    ' 정제를 켜 두세요.')
        return (f'<div class="note ok"><b>{name}</b> — 디지털 PDF · {info.total_pages}쪽<br>'
                f'글자 정보가 들어 있어 OCR·API 없이 무료로 바로 추출합니다.{bad}{big}</div>')
    if info and info.garbled_pages:
        return (f'<div class="note info"><b>{name}</b> — 글자 정보가 깨진 PDF · {info.total_pages}쪽<br>'
                f'들어 있는 글자의 {len(info.garbled_pages)}쪽이 깨져 있어 스캔 PDF처럼 OCR로 읽습니다.'
                f' 2단계에서 읽는 방식을 고르세요.{big}</div>')
    pages = f" · {info.total_pages}쪽" if info else ""
    return (f'<div class="note info"><b>{name}</b> — 스캔 PDF{pages}<br>'
            f'이미지로 된 문서라 OCR이 필요합니다. 2단계에서 읽는 방식을 고르세요.{big}</div>')


def _results_location_html() -> str:
    return (f'<div class="note">결과는 <b>02_결과</b> 폴더에 자동으로 저장됩니다.<br>'
            f'<code>{html.escape(str(RESULTS_DIR))}</code></div>')


def _open_results_folder() -> str:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.startfile(RESULTS_DIR)  # noqa: S606 — 로컬 전용 도구, 탐색기로 결과 폴더 열기
        return ""
    except (AttributeError, OSError) as e:  # Windows 외 환경 또는 권한 문제
        return f"폴더를 열지 못했습니다({e}). 직접 여세요: `{RESULTS_DIR}`"


def _engine_guide_html() -> str:
    p = claude_vision.provider_name()
    if p == "ollama":
        ok = _engine_ok()
        model = html.escape(config.get_ollama_vision_model())
        status = (f'<div class="note ok">Ollama 연결됨 — 모델 <code>{model}</code></div>' if ok else
                  '<div class="note err">Ollama에 연결하지 못했습니다. Ollama 앱이 켜져 있는지, '
                  '모델이 설치돼 있는지 확인하세요.</div>')
        body = f"""
<p><b>로컬 Ollama는 API 키가 필요 없습니다.</b></p>
<ol>
  <li>Ollama 앱을 실행합니다.</li>
  <li>처음 한 번, 명령 프롬프트에서 <code>ollama pull {model}</code> 로 모델을 받습니다.</li>
  <li>아래 <b>연결 상태 다시 확인</b>을 누릅니다.</li>
</ol>
<p class="muted">CPU로 돌아가 쪽당 수 분 걸릴 수 있습니다.</p>"""
    else:
        cfg_key, env, console, url = _KEY_INFO[p]
        cls, msg = _key_state(cfg_key)
        status = f'<div class="note {cls}">{msg}</div>'
        names = ", ".join(f"<code>{html.escape(n)}</code>" for n in config.ENV_KEY_NAMES[cfg_key])
        body = f"""
<ol>
  <li><a href="{url}" target="_blank" rel="noopener">{console}</a>에서 API 키를 발급받습니다.</li>
  <li>Windows 검색창에 <b>환경 변수</b>를 입력하고 <b>계정의 환경 변수 편집</b>을 엽니다.</li>
  <li><b>사용자 변수</b>에서 <b>새로 만들기</b> → 변수 이름 <code>{env}</code>, 값에 발급받은 키를 붙여넣고 확인합니다.</li>
  <li>START_OCR 창을 닫고 <b>START_OCR.bat</b>을 다시 실행합니다. 환경변수는 프로그램이 시작할 때만 읽힙니다.</li>
</ol>
<p class="muted">인식하는 변수 이름(앞쪽 우선): {names}</p>"""
    cleanup = ""
    if p == "claude":
        cleanup = ('<div class="note warn" style="margin-top:10px">Claude 엔진을 고르면 '
                   '문장 정제는 쓸 수 없습니다(문장 정제는 Gemini 전용).</div>')
    elif p == "ollama":
        gcls, gmsg = _key_state("google_api_key")
        cleanup = ('<p style="margin-top:10px"><b>문장 정제</b>는 엔진과 관계없이 Google Gemini를 씁니다. '
                   f'변수 이름 <code>GEMINI_API_KEY</code>.</p><div class="note {gcls}">Gemini 키: {gmsg}</div>')
    return f'<div class="guide">{status}{body}{cleanup}</div>'


def _billing_html() -> str:
    """현재 provider 에 맞는 사용량/요금 콘솔 안내 HTML."""
    if claude_vision.provider_name() == "claude":
        url, console = "https://console.anthropic.com/settings/billing", "Anthropic 콘솔"
        lead = "실제 사용량과 요금은"
    else:
        url, console = "https://aistudio.google.com/", "Google AI Studio"
        lead = ("로컬 Ollama는 요금이 없습니다. 문장 정제(Gemini) 요금은"
                if claude_vision.provider_name() == "ollama" else "실제 사용량과 요금은")
    return (f'<div class="note guide" style="margin-top:8px">{lead} '
            f'<a href="{url}" target="_blank" rel="noopener">{console}</a>에서 확인하세요.</div>')


def _history_table() -> list[list]:
    stats = usage_tracker.get_stats()
    eng   = claude_vision.provider_label()
    rows = []
    for h in reversed(stats.get("history", [])[-20:]):
        rows.append([
            h.get("time", ""),
            f"{eng} OCR" if h.get("type") == "vision" else "문장 정제/보정",
            h.get("in", 0),
            h.get("out", 0),
            f"${h.get('cost', 0):.5f}",
        ])
    return rows if rows else [["—", "—", 0, 0, "$0.00000"]]


# 기록 표는 gr.Dataframe 대신 HTML — Dataframe 은 숨겨진 탭에서 값이 바뀌면 그 탭을 여는 순간
# 크기 계산을 반복하며 브라우저가 멈춘다(RETRO 오류 10 · 2026-09-27 재현). HTML 은 그 과정이 없다.
_USAGE_HEADERS = ["시간", "유형", "입력토큰", "출력토큰", "비용(USD)"]
_RECORDS_HEADERS = ["처리일시", "원본 파일명", "전체p", "빈p", "엔진 모드",
                    "결과 크기", "결과파일", "원본파일", "ID"]


def _table_html(headers: list[str], rows: list[list], max_height: int) -> str:
    esc = lambda v: html.escape(str(v))
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return (f'<div class="rec-table" style="max-height:{max_height}px;overflow:auto">'
            f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>")


def _usage_table_html() -> str:
    return _table_html(_USAGE_HEADERS, _history_table(), 160)


def _records_table_html() -> str:
    return _table_html(_RECORDS_HEADERS, storage_manager.get_history_table(), 420)


def _should_save_original() -> bool:
    """설정에서 원본 파일 보관 여부 확인."""
    return bool(config.get("save_original_files", False))


def _storage_stats_html() -> str:
    s = storage_manager.get_stats()
    cells = [(s["history_count"], "처리 기록"), (s["result_count"], "보관된 결과"),
             (s["upload_count"], "보관된 원본"), (f'{s["total_size_mb"]} MB', "사용 용량")]
    grid = "".join(f"<div class='stat'><b>{v}</b><span>{k}</span></div>" for v, k in cells)
    return (f"<div class='stats'>{grid}</div>"
            f"<p class='step-hint' style='margin-top:8px;max-width:none'>내부 보관소: "
            f"<code>{html.escape(str(s['storage_path']))}</code></p>")


def _history_choices() -> list[tuple[str, str]]:
    """처리 기록 드롭다운 선택지 — (표시: 일시 · 파일명, 값: id)."""
    return [(f"{e.get('timestamp', '')[:16]} · {e.get('original_name', '')}", e["id"])
            for e in storage_manager.load_history() if e.get("id")]


# ══════════════════════════════════════════════════════════════════════════════
# 실행
# ══════════════════════════════════════════════════════════════════════════════

def _port_in_use(port: int = 7860) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    # 이미 떠 있는 서버가 있으면 새로 띄우지 않는다 — 띄우면 launch 에서 포트 충돌로 죽으면서
    # 아래 ocr_server.pid 를 죽은 번호로 덮어써, STOP/START 가 살아 있는 서버를 못 알아봤다(2026-11-06)
    if _port_in_use():
        print("이미 http://localhost:7860 에서 서버가 실행 중입니다 — 새로 띄우지 않습니다.")
        return
    demo = build_ui()
    print("\n✅ OCR 웹 UI 시작 (로컬 엔진: RapidOCR PP-OCRv5 한글)")
    print("   브라우저: http://localhost:7860\n")
    # allowed_paths: 다운로드 버튼이 02_결과/ 의 결과 파일을 그대로 내려줄 수 있게
    # 허용한다. Gradio는 기본적으로 작업 폴더·임시 폴더 밖의 파일 전송을 막아
    # (InvalidPathError) 산출물이 정상 생성돼도 다운로드 단계에서만 실패했다.
    # 서버는 127.0.0.1 에만 바인딩되므로 노출 범위는 이 PC로 한정된다.
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    # 실제 서버 프로세스 번호 — venv 의 python.exe 는 진짜 파이썬을 자식으로 띄우는 실행기라 START 가 저장한
    # 번호와 7860 을 연 프로세스가 다르다. STOP/START 는 이 번호로 '이 프로그램의 서버'인지 확인한다
    try:
        (Path(__file__).parent / "ocr_server.pid").write_text(str(os.getpid()), encoding="ascii")
    except OSError:
        pass
    demo.launch(server_name="127.0.0.1", server_port=7860,
                share=False, inbrowser=True, css=_CSS, theme=_THEME,
                allowed_paths=[str(RESULTS_DIR)])


if __name__ == "__main__":
    main()
