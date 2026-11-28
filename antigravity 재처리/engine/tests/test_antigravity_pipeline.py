# -*- coding: utf-8 -*-
"""Antigravity 재처리 프로그램 종류별 모듈 및 통합 파이프라인 단위 테스트."""
from __future__ import annotations

from pathlib import Path
import sys

SUITE_ENGINE_DIR = Path(__file__).resolve().parent.parent
if str(SUITE_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(SUITE_ENGINE_DIR))

from modules import (
    p01_structure_reprocess,
    p02_spell_corrector,
    p03_spacing_corrector,
    p04_noise_cleaner,
    p05_paragraph_formatter,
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
