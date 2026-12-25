# -*- coding: utf-8 -*-
"""[종류 6] 자동 백업·품질 무결성 검증 게이트 및 리포트 모듈 (p06_quality_guard.py).

기능:
1. 실행 전 대상 파일 원본을 _백업/antigravity_재처리_백업_{시각}/ 에 자동 백업
2. _책정보/{stem}.txt 존재 시 reprocess_book.quality()로 제목 매칭 수·순서·글자 보존율 검증
3. 최신 백업 폴더에서 원클릭 롤백(복원) 기능 제공
4. 실행 통계 및 파일별 변경 내역 마크다운 리포트 생성
"""
from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path

from modules import paths


_TARGET_RECORD = "_대상폴더.json"   # 백업이 어느 폴더의 것인지 — 복원할 때 다른 폴더에 덮어쓰지 않게


def create_backup_dir(prefix: str = "antigravity_재처리_백업", target_dir: Path | None = None) -> Path:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = paths.BACKUP_ROOT / f"{prefix}_{ts}"
    bdir.mkdir(parents=True, exist_ok=True)
    if target_dir is not None:
        record = json.dumps({"target_dir": str(Path(target_dir).resolve())}, ensure_ascii=False)
        paths.write_text_safe(bdir / _TARGET_RECORD, record)
    return bdir


def _backup_target(backup_dir: Path) -> Path:
    """백업의 원래 폴더. 기록이 없는 예전 백업은 기본 폴더(_재처리)의 것으로 본다."""
    record = backup_dir / _TARGET_RECORD
    if not record.is_file():
        return paths.DEFAULT_TARGET_DIR.resolve()
    return Path(json.loads(paths.read_text_safe(record))["target_dir"])


def backup_file(src: Path, backup_dir: Path, base_folder: Path) -> Path:
    """폴더 상대 구조를 유지하며 파일을 백업한다."""
    try:
        rel = src.relative_to(base_folder)
    except ValueError:
        rel = Path(src.name)
    dst = backup_dir / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copy2(src, dst)
    return dst


def verify_md_quality(stem: str, orig_text: str, new_text: str) -> tuple[bool, str]:
    """마크다운 재처리 결과의 품질 게이트 통과 여부를 판정한다."""
    import reprocess_book as rb

    info_path = paths.INFO_DIR / f"{stem}.txt"
    if not info_path.exists():
        # 책정보가 없는 일반 파일은 한글/영문 본문 글자 3% 이상 급감 여부만 점검
        orig_len = len(orig_text.strip())
        new_len = len(new_text.strip())
        if orig_len >= 200 and (orig_len - new_len) / orig_len > 0.03:
            return False, "본문 분량 3% 초과 감소"
        return True, "정상"

    info = rb.read_book_info(info_path)
    entries = info.get("toc", [])
    if not entries:
        return True, "정상(차례 항목 없음)"

    q_before = rb.quality(entries, orig_text, orig_text)
    q_after = rb.quality(entries, orig_text, new_text)

    if q_after["found"] < q_before["found"]:
        return False, f"제목 매칭 감소({q_before['found']}→{q_after['found']})"
    if q_after["order_breaks"] > q_before["order_breaks"]:
        return False, f"제목 순서 어긋남({q_after['order_breaks']}건)"
    if q_after["misplaced"] > q_before["misplaced"] and not q_after["ok"]:
        return False, f"쪽과 먼 제목 증가({q_before['misplaced']}→{q_after['misplaced']})"
    if q_after["loss"] > 0.03:
        return False, f"본문 손실 초과({q_after['loss']:.1%})"
    return True, f"합격(제목 {q_after['found']}/{q_after['total']})"


def write_summary_report(summary: dict) -> Path:
    """실행 완료 후 _백업 폴더에 마크다운 결과 리포트를 생성한다."""
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = paths.BACKUP_ROOT / f"antigravity_재처리_리포트_{ts}.md"
    lines = [
        f"# Antigravity 재처리 실행 리포트 ({ts})",
        "",
        "## 1. 실행 요약",
        "",
        "| 항목 | 수치 / 내용 |",
        "|---|---|",
        f"| 대상 폴더 | `{summary.get('target_dir', '')}` |",
        f"| 백업 폴더 | `{summary.get('backup_dir', '백업 안 함')}` |",
        f"| 전체 대상 파일 | {summary.get('total_files', 0)}개 |",
        f"| 편집 반영(수정됨) | {summary.get('modified_files', 0)}개 |",
        f"| 변경 없음(원문 양호) | {summary.get('unchanged_files', 0)}개 |",
        f"| 줄 위치 보존 모드 전환 | {summary.get('line_preserved_files', 0)}개 |",
        f"| 품질 검증 불합격(원본 유지) | {summary.get('rejected_files', 0)}개 |",
        f"| 총 교정·편집 건수 | {summary.get('total_edits', 0):,}건 |",
        f"| 소요 시간 | {summary.get('elapsed_sec', 0.0):.1f}초 |",
        "",
        "## 2. 세부 프로세스별 교정 건수",
        "",
        "| 프로세스 종류 | 적용 여부 | 누적 교정 건수 |",
        "|---|---|---|",
        f"| 02. 맞춤법 및 OCR 오탈자 교정 | {'O' if summary.get('opts', {}).get('run_p02_spelling') else '-'} | {summary.get('counts', {}).get('p02_spelling', 0):,}건 |",
        f"| 03. 띄어쓰기 및 문장경계 교정 | {'O' if summary.get('opts', {}).get('run_p03_spacing') else '-'} | {summary.get('counts', {}).get('p03_spacing', 0):,}건 |",
        f"| 04. 스캔 노이즈 및 기호 제거 | {'O' if summary.get('opts', {}).get('run_p04_noise') else '-'} | {summary.get('counts', {}).get('p04_noise', 0):,}건 |",
        f"| 05. 단어·단락 연결 및 줄바꿈 | {'O' if summary.get('opts', {}).get('run_p05_paragraph') else '-'} | {summary.get('counts', {}).get('p05_paragraph', 0):,}건 |",
        "",
    ]
    paths.write_text_safe(report_path, "\n".join(lines) + "\n")
    return report_path


def restore_latest_backup(target_dir: Path) -> tuple[int, str]:
    """대상 폴더의 가장 최근 백업에서 파일을 복원한다. 다른 폴더의 백업과 빈 백업(바뀐 것이 없던 실행)은 건너뛴다."""
    target = Path(target_dir).resolve()
    for pattern in ("antigravity_재처리_백업_*", "재처리_편집전_*"):
        for backup in sorted(paths.BACKUP_ROOT.glob(pattern), reverse=True):
            files = [f for f in backup.rglob("*") if f.is_file() and f.suffix.lower() in (".md", ".txt")]
            if not files or _backup_target(backup) != target:
                continue
            for bfile in files:
                dst = target_dir / bfile.relative_to(backup)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bfile, dst)
            return len(files), str(backup)
    return 0, "이 폴더의 백업을 찾지 못했습니다."
