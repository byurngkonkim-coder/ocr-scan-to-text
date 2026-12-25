# -*- coding: utf-8 -*-
"""통합 및 종류별 개별 파이프라인 실행 엔진 (pipeline_runner.py).

폴더 내의 텍스트 파일(.txt) 및 마크다운 파일(.md)에 대해
사용자가 선택한 재처리·편집 프로세스(01~06)를 일괄 수행한다.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Callable

from modules import (
    p01_structure_reprocess,
    p02_spell_corrector,
    p03_spacing_corrector,
    p04_noise_cleaner,
    p05_paragraph_formatter,
    p06_quality_guard,
    paths,
)


@dataclass
class PipelineOptions:
    target_dir: Path = paths.DEFAULT_TARGET_DIR
    include_md: bool = True
    include_txt: bool = True
    recursive: bool = False
    backup_enabled: bool = True
    run_p01_structure: bool = False
    run_p02_spelling: bool = True
    run_p03_spacing: bool = True
    run_p04_noise: bool = True
    run_p05_paragraph: bool = True
    run_p06_quality: bool = True


def collect_target_files(opts: PipelineOptions) -> list[Path]:
    """지정된 폴더에서 조건에 맞는 .md / .txt 파일 목록을 수집한다 (_책정보, _백업 등 내부 폴더 제외)."""
    tdir = Path(opts.target_dir)
    if not tdir.exists():
        return []
    exts = set()
    if opts.include_md:
        exts.add(".md")
    if opts.include_txt:
        exts.add(".txt")
    if not exts:
        return []

    iterator = tdir.rglob("*") if opts.recursive else tdir.iterdir()
    files = []
    for p in sorted(iterator):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        # 내부 메타 폴더(_책정보, _표, _백업) 및 임시 파일 제외
        if any(part.startswith("_책정보") or part.startswith("_표") or part.startswith("_백업") for part in p.parts):
            continue
        if p.name.endswith(".tmp") or "_원문." in p.name or "_정제중" in p.name or "_OCR중" in p.name:
            continue
        files.append(p)
    return files


def process_text_content(
    text: str,
    is_md: bool,
    opts: PipelineOptions,
    allow_line_changes: bool = True,
) -> tuple[str, dict[str, int]]:
    """단일 문서 텍스트에 선택된 편집 단계(02~05)를 적용한다."""
    front, body = paths.split_front_and_body(text, is_md=is_md)
    counts = {"p02_spelling": 0, "p03_spacing": 0, "p04_noise": 0, "p05_paragraph": 0}

    # 1) 스캔 노이즈 및 중복 에코 문단 제거
    if opts.run_p04_noise:
        body, c_noise = p04_noise_cleaner.apply_noise_cleaning(body, allow_line_changes=allow_line_changes)
        counts["p04_noise"] += c_noise

    # 2) 끊어진 단어·단락 연결 (줄바꿈/문단 병합 먼저 수행 후 맞춤법·띄어쓰기 적용)
    if opts.run_p05_paragraph:
        if allow_line_changes:
            body, c_join = p05_paragraph_formatter.join_broken_paragraphs_and_bullets(body)
            counts["p05_paragraph"] += c_join
        body, c_word = p05_paragraph_formatter.merge_broken_words(body)
        counts["p05_paragraph"] += c_word

    # 3) 맞춤법 및 OCR 오탈자 교정
    if opts.run_p02_spelling:
        body, c_spell = p02_spell_corrector.apply_spell_correction(body)
        counts["p02_spelling"] += c_spell

    # 4) 띄어쓰기 및 문장 경계 교정
    if opts.run_p03_spacing:
        body, c_space = p03_spacing_corrector.apply_spacing_correction(body)
        counts["p03_spacing"] += c_space

    # 5) 가독성을 위한 대화문 분리 및 장문 벽돌 문단 줄바꿈
    if opts.run_p05_paragraph and allow_line_changes:
        body, c_break = p05_paragraph_formatter.readable_paragraph_breaks(body)
        counts["p05_paragraph"] += c_break

    new_text = (front + body.lstrip("\n")) if front else body
    if text.endswith("\n") and not new_text.endswith("\n"):
        new_text += "\n"
    return new_text, counts


def run_pipeline(
    opts: PipelineOptions,
    progress_cb: Callable[[int, int, str, str], None] | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> dict:
    """전체 파이프라인을 실행하고 요약 결과 사전을 반환한다."""
    t0 = time.time()
    target_dir = Path(opts.target_dir)

    structure_result = None
    if opts.run_p01_structure:
        # 대상 폴더가 _재처리 이면 상위(02_결과)에서, 아니면 해당 폴더에서 미처리분 구조화 실행
        src_results = target_dir.parent if target_dir.name == "_재처리" else target_dir
        structure_result = p01_structure_reprocess.reprocess_unprocessed_books(
            results_dir=src_results, progress_cb=progress_cb
        )

    files = collect_target_files(opts)
    backup_dir = p06_quality_guard.create_backup_dir(target_dir=target_dir) if (opts.backup_enabled and files) else None

    total_counts = {"p02_spelling": 0, "p03_spacing": 0, "p04_noise": 0, "p05_paragraph": 0}
    modified_files = 0
    unchanged_files = 0
    line_preserved_files = 0
    rejected_files = 0

    for idx, fpath in enumerate(files, 1):
        if stop_check and stop_check():
            break

        orig_text = paths.read_text_safe(fpath)
        is_md = fpath.suffix.lower() == ".md"
        stem = fpath.name.removesuffix(fpath.suffix)

        new_text, file_counts = process_text_content(
            orig_text, is_md=is_md, opts=opts, allow_line_changes=True
        )

        # 품질 검증 게이트 (06): 단락 병합/분할로 인해 쪽 비율 제목 위치가 어긋나면 줄 위치 보존 모드로 재실행
        if opts.run_p06_quality and is_md:
            ok, reason = p06_quality_guard.verify_md_quality(stem, orig_text, new_text)
            if not ok:
                new_text, file_counts = process_text_content(
                    orig_text, is_md=is_md, opts=opts, allow_line_changes=False
                )
                line_preserved_files += 1
                ok, reason = p06_quality_guard.verify_md_quality(stem, orig_text, new_text)
                if not ok:      # 다시 만든 글도 불합격 — 원본을 그대로 둔다
                    rejected_files += 1
                    if progress_cb:
                        progress_cb(idx, len(files), fpath.name, f"품질 검증 불합격 — 원본 유지({reason})")
                    continue

        for k, v in file_counts.items():
            total_counts[k] += v

        file_edits = sum(file_counts.values())
        if new_text != orig_text:
            if backup_dir is not None:
                p06_quality_guard.backup_file(fpath, backup_dir, target_dir)
            paths.write_text_safe(fpath, new_text)
            modified_files += 1
            status_msg = f"수정 완료 ({file_edits:,}건 교정)"
        else:
            unchanged_files += 1
            status_msg = "변경 없음"

        if progress_cb:
            progress_cb(idx, len(files), fpath.name, status_msg)

    elapsed = time.time() - t0
    summary = {
        "target_dir": str(target_dir),
        "backup_dir": str(backup_dir) if backup_dir else "",
        "total_files": len(files),
        "modified_files": modified_files,
        "unchanged_files": unchanged_files,
        "line_preserved_files": line_preserved_files,
        "rejected_files": rejected_files,
        "total_edits": sum(total_counts.values()),
        "counts": total_counts,
        "elapsed_sec": elapsed,
        "structure_result": structure_result,
        "opts": {
            "run_p01_structure": opts.run_p01_structure,
            "run_p02_spelling": opts.run_p02_spelling,
            "run_p03_spacing": opts.run_p03_spacing,
            "run_p04_noise": opts.run_p04_noise,
            "run_p05_paragraph": opts.run_p05_paragraph,
            "run_p06_quality": opts.run_p06_quality,
        },
    }
    if opts.run_p06_quality and files:
        report_path = p06_quality_guard.write_summary_report(summary)
        summary["report_path"] = str(report_path)
    else:
        summary["report_path"] = ""
    return summary


def main_cli():
    parser = argparse.ArgumentParser(description="Antigravity 스캔 추출 텍스트 재처리 프로그램")
    parser.add_argument("--folder", type=str, default=str(paths.DEFAULT_TARGET_DIR), help="처리할 대상 폴더 경로")
    parser.add_argument(
        "--mode",
        choices=["all", "structure", "spelling", "spacing", "noise", "paragraph", "quality"],
        default="all",
        help="실행할 프로그램 종류",
    )
    parser.add_argument("--recursive", action="store_true", help="하위 폴더 포함 여부")
    parser.add_argument("--no-backup", action="store_true", help="백업 생략 여부")
    args = parser.parse_args()

    opts = PipelineOptions(
        target_dir=Path(args.folder),
        recursive=args.recursive,
        backup_enabled=not args.no_backup,
        run_p01_structure=(args.mode == "structure"),
        run_p02_spelling=(args.mode in ("all", "spelling")),
        run_p03_spacing=(args.mode in ("all", "spacing")),
        run_p04_noise=(args.mode in ("all", "noise")),
        run_p05_paragraph=(args.mode in ("all", "paragraph")),
        run_p06_quality=True,
    )

    def _cli_progress(cur: int, tot: int, fname: str, msg: str):
        if cur % 25 == 0 or cur == tot or tot <= 20:
            print(f"[{cur}/{tot}] {fname} -> {msg}")

    print(f"=== Antigravity 재처리 시작 (모드: {args.mode}, 대상: {opts.target_dir}) ===")
    res = run_pipeline(opts, progress_cb=_cli_progress)
    print(
        f"=== 완료: 전체 {res['total_files']}개 중 {res['modified_files']}개 업데이트 "
        f"(총 {res['total_edits']:,}건 교정, {res['elapsed_sec']:.1f}초) ==="
    )
    if res.get("report_path"):
        print(f"리포트 저장: {res['report_path']}")


if __name__ == "__main__":
    main_cli()
