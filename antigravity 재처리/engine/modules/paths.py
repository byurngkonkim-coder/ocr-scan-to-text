# -*- coding: utf-8 -*-
'''동적 경로 앵커링 및 안전 파일 입출력 모듈 (paths.py).

project-tidy 2계층 아키텍처에 따라 engine/modules/ 하위에 위치하더라도
SUITE_DIR(antigravity 재처리 루트)와 PROJECT_ROOT(상위 OCR 프로젝트 루트)를
상대 위치(parents[N])로 동적 탐색하며 하드코딩된 절대경로를 일절 사용하지 않는다.
'''
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

def _find_suite_dir() -> Path:
    here = Path(__file__).resolve()
    # engine/modules/paths.py 인 경우 parents[2]가 SUITE_DIR
    if here.parent.name == "modules" and here.parent.parent.name == "engine":
        return here.parents[2]
    # modules/paths.py 인 경우 parents[1]이 SUITE_DIR
    return here.parents[1]

SUITE_DIR = _find_suite_dir()
SUITE_ENGINE_DIR = SUITE_DIR / "engine" if (SUITE_DIR / "engine").is_dir() else SUITE_DIR
DOCS_DIR = SUITE_DIR / "docs"
SUITE_BACKUP_DIR = SUITE_DIR / "_백업"

def _find_project_root() -> Path:
    # SUITE_DIR의 상위 폴더들을 순회하며 engine/core 가 존재하는 OCR 메인 루트를 동적 탐색
    for anc in (SUITE_DIR.parent, *SUITE_DIR.parents):
        if (anc / "engine" / "core").is_dir():
            return anc
        cand = anc / "01_OCR_스캔파일텍스트추출프로그램"
        if (cand / "engine" / "core").is_dir():
            return cand
    return SUITE_DIR.parent

PROJECT_ROOT = _find_project_root()
ENGINE_DIR = PROJECT_ROOT / "engine"
TOOLS_DIR = ENGINE_DIR / "tools"
RESULTS_DIR = PROJECT_ROOT / "02_결과"
DEFAULT_TARGET_DIR = RESULTS_DIR / "_재처리"
INFO_DIR = DEFAULT_TARGET_DIR / "_책정보"
BASELINE_FILE = DEFAULT_TARGET_DIR / "_점검기준.json"
BACKUP_ROOT = PROJECT_ROOT / "_백업"
USER_TYPOS_FILE = ENGINE_DIR / "user_typos.tsv"
LOG_DOC_FILE = PROJECT_ROOT / "docs" / "순차개선_기록.md"

for _p in (str(SUITE_ENGINE_DIR), str(SUITE_DIR), str(ENGINE_DIR), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def find_manual_file() -> Path | None:
    for cand in (
        DOCS_DIR / "사용매뉴얼_Antigravity_재처리.html",
        SUITE_DIR / "사용매뉴얼_Antigravity_재처리.html",
        DOCS_DIR / "사용매뉴얼_Antigravity_재처리.md",
        SUITE_DIR / "사용매뉴얼_Antigravity_재처리.md",
    ):
        if cand.is_file():
            return cand
    return None


def read_text_safe(path: Path) -> str:
    '''UTF-8(BOM 포함) 우선, 실패 시 CP949로 안전하게 텍스트를 읽는다 (깨짐 확정 방지).
    줄바꿈은 '\\n' 으로 통일해 돌려준다 — 규칙들은 '\\n' 기준이라, '\\r' 이 남으면 고친 줄에서만
    '\\r' 이 빠져 CRLF·LF 가 섞인다(2026-11-15 결과 480개). 쓸 때 write_text_safe 가 원래 방식으로 되돌린다.'''
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp949"):
        try:
            return raw.decode(enc).replace("\r\n", "\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _newline_of(path: Path) -> str:
    '''기존 파일이 쓰던 줄바꿈(CRLF 가 더 많으면 '\\r\\n'). 새 파일은 '\\n'.'''
    if not path.is_file():
        return "\n"
    raw = path.read_bytes()
    crlf = raw.count(b"\r\n")
    return "\r\n" if crlf > raw.count(b"\n") - crlf else "\n"


def write_text_safe(path: Path, text: str) -> None:
    '''임시 파일에 먼저 쓴 뒤 원자적으로 교체(Atomic Replace)하여 중단 시 파일 손상을 막는다.
    덮어쓰는 파일은 원래 줄바꿈 방식(CRLF/LF)을 그대로 지킨다.'''
    path.parent.mkdir(parents=True, exist_ok=True)
    newline = _newline_of(path)
    text = text.replace("\r\n", "\n")
    if newline != "\n":
        text = text.replace("\n", newline)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def split_front_and_body(text: str, is_md: bool = True) -> tuple[str, str]:
    '''마크다운(.md) 또는 텍스트(.txt)에서 상단 메타데이터/차례 영역과 본문 영역을 분리한다.'''
    if not text:
        return "", ""
    lines = text.split("\n")
    if is_md:
        toc_idx = None
        for i, ln in enumerate(lines[:40]):
            if ln.strip() == "# 차례":
                toc_idx = i
                break
        if toc_idx is not None:
            i = toc_idx + 1
            while i < len(lines):
                s = lines[i].strip()
                if not s or s.startswith("- ") or s.startswith("* "):
                    i += 1
                else:
                    break
            return "\n".join(lines[:i]).rstrip() + "\n\n", "\n".join(lines[i:])

        if lines and lines[0].startswith(">"):
            i = 0
            while i < len(lines) and (lines[i].startswith(">") or not lines[i].strip()):
                i += 1
            return "\n".join(lines[:i]).rstrip() + "\n\n", "\n".join(lines[i:])
    else:
        for i, ln in enumerate(lines[:20]):
            if re.match(r"^[─═=\-]{20,}$", ln.strip()):
                return "\n".join(lines[: i + 1]) + "\n\n", "\n".join(lines[i + 1 :])

    return "", text


def is_protected_line(line: str) -> bool:
    '''제목(#), 표(|), 인용 메타(>), 페이지 마커([p.N], [페이지 N]), 구분선은 구조 줄로 보호한다.'''
    s = line.strip()
    if not s:
        return True
    if s.startswith("#") or s.startswith("|") or s.startswith(">"):
        return True
    if re.fullmatch(r"\[p\.\d+\]|\[페이지\s*\d+\]|##\s*페이지\s*\d+", s):
        return True
    if re.match(r"^[─═=\-]{15,}$", s):
        return True
    return False
