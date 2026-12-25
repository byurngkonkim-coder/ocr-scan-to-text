# -*- coding: utf-8 -*-
"""Antigravity 재처리 프로그램 종류별 모듈 및 통합 파이프라인 단위 테스트."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

SUITE_ENGINE_DIR = Path(__file__).resolve().parent.parent
if str(SUITE_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(SUITE_ENGINE_DIR))

from modules import (
    p01_structure_reprocess,
    p02_spell_corrector,
    p03_spacing_corrector,
    p04_noise_cleaner,
    p05_paragraph_formatter,
    p06_quality_guard,
    paths,
    pipeline_runner,
)


def test_p02_spell_correction():
    sample = "젊은이, 왜 기분이 언짧은가? 지팡이에 의지혜 걷는 노인이 무릎을 끓고 말했다."
    fixed, cnt = p02_spell_corrector.apply_spell_correction(sample)
    assert "언짢은가" in fixed
    assert "의지해 걷는" in fixed
    assert "무릎을 꿇고" in fixed
    assert cnt >= 3


def test_p03_spacing_correction():
    sample = "그와 함께 욕심도 커져만 갔다본문에서는 돈으로 따질 수없는 건강을 잃기도한다."
    fixed, cnt = p03_spacing_corrector.apply_spacing_correction(sample)
    assert "갔다. 본문에서는" in fixed
    assert "수 없는" in fixed
    assert "잃기도 한다" in fixed
    assert cnt >= 3


def test_p03_keeps_correct_spacing():
    """2026-11-15 재처리본 466권·결과 486권 실측 오교정 — 닫는 따옴표 앞 띄움 19,077곳,
    '수밖에'→'수 밖에' 6,048곳, '잘하는'→'잘 하는' 2,143곳. 이 셋은 그대로 둬야 한다."""
    keep = [
        '"영포가 반란을 일으킨 것은 당연합니다."',
        '그는 "무궁무진하다."라고 말했다.',
        "그때 '정말 그렇다.'고 답했다.",
        "구사하는 수밖에 없다.",
        "복귀할 수밖에 없었다는 사실이다.",
        "말을 잘하는 것은 더듬는 것과 같다.",
        "요리를 잘한다. 일도 잘하고 공부도 잘했다.",
    ]
    for s in keep:
        fixed, _ = p03_spacing_corrector.apply_spacing_correction(s)
        assert fixed == s, (s, fixed)
    # 맞는 교정은 그대로 남긴다 — '잘 알다'는 띄어 쓰고, 마침표 뒤 붙은 한글·여는 둥근 따옴표는 띄운다
    fixed, _ = p03_spacing_corrector.apply_spacing_correction("그는 잘알고 있었다.그는 말했다.“가자”")
    assert fixed == "그는 잘 알고 있었다. 그는 말했다. “가자”"


def test_p04_noise_cleaning():
    sample = "대표작 <세상을 보는 지혜)와 {세상을 보는 지혜)는 공감의 부족을 지적하며 유명하다3 식당에서 만났다."
    fixed, cnt = p04_noise_cleaner.apply_noise_cleaning(sample)
    assert "〈세상을 보는 지혜〉" in fixed
    assert "《세상을 보는 지혜》" in fixed
    assert "유명하다. 식당에서" in fixed
    assert cnt >= 3


def test_p04_p03_keep_numbers_brackets_particles():
    """2026-11-15 실측 오교정 — 쉼표 뒤 숫자 지움(글자 소실), 따옴표·대괄호 짝을 『』로 바꿈,
    닫는 따옴표 뒤 조사 띄움. 이 셋은 그대로 둬야 한다."""
    keep_noise = [
        "1등급 객사는 ‘대사’,2등급 객사는 ‘행사’",          # ',2' → ', ' 로 숫자가 사라졌다
        "PT를 할때 1,2,3,5번을 설명하고",
        "구매할 경우,1주일 후 동일한 모델",
        '"길 []이 다르면 서로 도모하지 않는다."',          # → '『길 [』이 …' 로 바뀌었다
        '그는"[사람으로서의] 훌륭함의 평판을',
        '기사가 실렸다."여성 리더가 현실이다',
    ]
    for s in keep_noise:
        fixed, _ = p04_noise_cleaner.apply_noise_cleaning(s, allow_line_changes=False)
        assert fixed == s, (s, fixed)
    keep_space = ["'발전'에 대한 믿음", "'경영 전략'자체가 모호하다", '"해야 할 일"에 대한 목록']
    for s in keep_space:
        fixed, _ = p03_spacing_corrector.apply_spacing_correction(s)
        assert fixed == s, (s, fixed)


def test_p05_paragraph_and_broken_words():
    sample = (
        "우리 개는 스 코들 랜드 출신이며 마 키 아 밸리의 책을 읽었다. 미국 제32대\n"
        "- 대통령 프랭클린 루스벨트가 말했다.\n\n"
        '그는 종일 인상을 찌푸리고 있었다 "젊은이, 왜 기분이 언짢은가?"'
    )
    fixed, cnt = p05_paragraph_formatter.apply_paragraph_formatting(sample, allow_line_changes=True)
    assert "스코틀랜드" in fixed
    assert "마키아벨리" in fixed
    assert "미국 제32대 대통령 프랭클린" in fixed
    assert '찌푸리고 있었다.\n\n"젊은이' in fixed
    assert cnt >= 3


def test_end_to_end_folder_pipeline(tmp_path: Path):
    md_file = tmp_path / "sample_book.md"
    txt_file = tmp_path / "sample_note.txt"

    md_file.write_text(
        "> **문서 정보** — 테스트\n\n# 차례\n\n- 제1장 시작\n\n# 제1장 시작\n\n"
        "스 코들 랜드에서 무릎을 끓고 <세상을 보는 지혜)를 읽으며 따질 수없는 가치를 잃기도한다.\n",
        encoding="utf-8",
    )
    txt_file.write_text(
        "마 키 아 밸리는 의지혜 걷는 사람에게 언짧은 표정을 지었다본문에서는 이를 설명한다.\n",
        encoding="utf-8",
    )

    opts = pipeline_runner.PipelineOptions(
        target_dir=tmp_path,
        include_md=True,
        include_txt=True,
        backup_enabled=False,
        run_p01_structure=False,
        run_p02_spelling=True,
        run_p03_spacing=True,
        run_p04_noise=True,
        run_p05_paragraph=True,
        run_p06_quality=False,
    )
    res = pipeline_runner.run_pipeline(opts)
    assert res["total_files"] == 2
    assert res["modified_files"] == 2

    md_out = md_file.read_text(encoding="utf-8")
    assert "> **문서 정보**" in md_out
    assert "스코틀랜드" in md_out
    assert "무릎을 꿇고" in md_out
    assert "〈세상을 보는 지혜〉" in md_out
    assert "수 없는" in md_out
    assert "잃기도 한다" in md_out

    txt_out = txt_file.read_text(encoding="utf-8")
    assert "마키아벨리" in txt_out
    assert "의지해 걷는" in txt_out
    assert "언짢은" in txt_out
    assert "지었다. 본문에서는" in txt_out


def test_pipeline_keeps_line_endings(tmp_path: Path):
    """2026-11-15 실측: CRLF 로만 된 결과 480개가 도구를 거친 뒤 CRLF·LF 섞임이 됐다(고친 줄만 \\r 이 빠짐).
    원래 파일의 줄바꿈 방식을 그대로 지켜야 한다."""
    body = ("> **문서 정보** — 테스트\n\n# 차례\n\n- 제1장 시작\n\n# 제1장 시작\n\n"
            "스 코들 랜드에서 무릎을 끓고 읽으며 따질 수없는 가치를 잃기도한다.\n"
            "우리 개는 스 코들 랜드 출신이며 미국 제32대\n- 대통령 프랭클린 루스벨트가 말했다.\n\n끝.\n")
    crlf, lf = tmp_path / "crlf.md", tmp_path / "lf.md"
    crlf.write_bytes(body.replace("\n", "\r\n").encode("utf-8"))
    lf.write_bytes(body.encode("utf-8"))
    opts = pipeline_runner.PipelineOptions(target_dir=tmp_path, backup_enabled=False, run_p06_quality=False)
    res = pipeline_runner.run_pipeline(opts)
    assert res["modified_files"] == 2
    out = crlf.read_bytes()
    assert b"\r\n" in out and out.count(b"\n") == out.count(b"\r\n"), "CRLF 파일에 LF 만 남은 줄이 생겼다"
    assert b"\r" not in lf.read_bytes(), "LF 파일에 CR 이 생겼다"
    assert "무릎을 꿇고" in out.decode("utf-8")


def _folder(tmp_path: Path, name: str, text: str) -> Path:
    d = tmp_path / name
    d.mkdir()
    (d / "책.txt").write_text(text, encoding="utf-8")
    return d


def test_quality_failure_twice_keeps_original(tmp_path: Path, monkeypatch):
    """줄 위치 보존 모드로 다시 만든 글도 불합격이면 원본을 그대로 둔다 — 재검증 없이 저장하고 있었다(2026-12-25)."""
    monkeypatch.setattr(paths, "BACKUP_ROOT", tmp_path / "_백업")
    monkeypatch.setattr(p06_quality_guard, "verify_md_quality", lambda *a: (False, "본문 분량 3% 초과 감소"))
    d = tmp_path / "대상"
    d.mkdir()
    md = d / "책.md"
    md.write_text("그는 무릎을 끓고 말했다.\n", encoding="utf-8")
    res = pipeline_runner.run_pipeline(pipeline_runner.PipelineOptions(target_dir=d))
    assert md.read_text(encoding="utf-8") == "그는 무릎을 끓고 말했다.\n"
    assert (res["rejected_files"], res["modified_files"], res["total_edits"]) == (1, 0, 0)
    assert "불합격" in Path(res["report_path"]).read_text(encoding="utf-8")


def test_quality_fallback_that_passes_is_saved(tmp_path: Path, monkeypatch):
    """첫 결과만 불합격이고 줄 위치 보존 모드가 합격이면 예전처럼 저장한다."""
    monkeypatch.setattr(paths, "BACKUP_ROOT", tmp_path / "_백업")
    verdicts = iter([(False, "제목 순서 어긋남"), (True, "정상")])
    monkeypatch.setattr(p06_quality_guard, "verify_md_quality", lambda *a: next(verdicts))
    d = tmp_path / "대상"
    d.mkdir()
    (d / "책.md").write_text("그는 무릎을 끓고 말했다.\n", encoding="utf-8")
    res = pipeline_runner.run_pipeline(pipeline_runner.PipelineOptions(target_dir=d))
    assert "꿇고" in (d / "책.md").read_text(encoding="utf-8")
    assert (res["line_preserved_files"], res["rejected_files"], res["modified_files"]) == (1, 0, 1)


def test_restore_uses_only_backup_of_same_folder(tmp_path: Path, monkeypatch):
    """복원은 고른 폴더의 백업에서만 한다 — 가장 최근 백업이면 남의 폴더 것도 덮어썼다(2026-12-25)."""
    monkeypatch.setattr(paths, "BACKUP_ROOT", tmp_path / "_백업")
    a = _folder(tmp_path, "가", "가 폴더 원본\n")
    b = _folder(tmp_path, "나", "나 폴더 글\n")
    bdir = p06_quality_guard.create_backup_dir(target_dir=a)
    p06_quality_guard.backup_file(a / "책.txt", bdir, a)
    (a / "책.txt").write_text("고친 글\n", encoding="utf-8")

    assert p06_quality_guard.restore_latest_backup(b)[0] == 0
    assert (b / "책.txt").read_text(encoding="utf-8") == "나 폴더 글\n"
    assert p06_quality_guard.restore_latest_backup(a)[0] == 1
    assert (a / "책.txt").read_text(encoding="utf-8") == "가 폴더 원본\n"
    assert [p.name for p in a.iterdir()] == ["책.txt"], "백업의 기록 파일이 대상 폴더로 따라왔다"


def test_restore_skips_empty_backup(tmp_path: Path, monkeypatch):
    """바뀐 것이 없던 실행이 남긴 빈 백업 때문에 그 앞 백업을 못 되돌렸다(2026-12-25)."""
    root = tmp_path / "_백업"
    monkeypatch.setattr(paths, "BACKUP_ROOT", root)
    d = _folder(tmp_path, "대상", "원본\n")
    old = p06_quality_guard.create_backup_dir(target_dir=d)
    p06_quality_guard.backup_file(d / "책.txt", old, d)
    old.rename(root / "antigravity_재처리_백업_20200101_000000")
    p06_quality_guard.create_backup_dir(target_dir=d)
    (d / "책.txt").write_text("고친 글\n", encoding="utf-8")
    assert p06_quality_guard.restore_latest_backup(d)[0] == 1
    assert (d / "책.txt").read_text(encoding="utf-8") == "원본\n"


def test_restore_old_backup_without_record_only_to_default_folder(tmp_path: Path, monkeypatch):
    """대상 기록이 없는 예전 백업은 기본 폴더(_재처리)에만 되돌린다."""
    root = tmp_path / "_백업"
    monkeypatch.setattr(paths, "BACKUP_ROOT", root)
    d = _folder(tmp_path, "기본", "고친 글\n")
    other = _folder(tmp_path, "다른", "다른 글\n")
    monkeypatch.setattr(paths, "DEFAULT_TARGET_DIR", d)
    old = root / "재처리_편집전_20200101_000000"
    old.mkdir(parents=True)
    (old / "책.txt").write_text("원본\n", encoding="utf-8")
    assert p06_quality_guard.restore_latest_backup(other)[0] == 0
    assert p06_quality_guard.restore_latest_backup(d)[0] == 1
    assert (d / "책.txt").read_text(encoding="utf-8") == "원본\n"


def test_structure_refuses_folder_outside_results(tmp_path: Path):
    """구조화는 02_결과 만 다룬다 — 다른 폴더면 아무것도 만들기 전에 까닭을 알린다
    (_재처리/_책정보 를 만든 뒤 FileNotFoundError 로 죽었다, 2026-12-25)."""
    (tmp_path / "20990101_000000_책_저자.md").write_text("본문\n", encoding="utf-8")
    with pytest.raises(ValueError, match="02_결과"):
        p01_structure_reprocess.reprocess_unprocessed_books(tmp_path)
    assert not (tmp_path / "_재처리").exists()
