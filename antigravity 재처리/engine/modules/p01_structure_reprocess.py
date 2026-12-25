# -*- coding: utf-8 -*-
"""[종류 1] 목차·제목 구조화 및 미처리 원본 순차 재처리 모듈 (p01_structure_reprocess.py).

기능:
1. 02_결과/ 내 미처리 원본(.md) 또는 _쪽원문.json을 기반으로 _책정보/{stem}.txt 생성 및
   reprocess_book.reprocess() 실행 (차례 매칭, 본문 장·절 제목 세우기, 페이지 마커 삽입).
2. 본문 내 # 머리말 / # 서문 직전에 중복 추출된 에코 문단(pre-heading echo) 제거.
"""
from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Callable

from modules import paths


def drop_duplicate_pre_heading_echo(body: str) -> tuple[str, int]:
    """# 머리말 / # 서문 등 제목 줄 바로 앞에 똑같이 중복 추출된 문단이 있으면 제거한다."""
    paras = body.split("\n\n")
    out = []
    removed = 0
    i = 0
    while i < len(paras):
        if (
            i + 2 < len(paras)
            and paras[i + 1].strip().startswith("#")
            and not paras[i].strip().startswith("#")
            and not paras[i].strip().startswith("[p.")
        ):
            p_before = re.sub(r"\s+", "", paras[i])
            p_after = re.sub(r"\[p\.\d+\]|\s+", "", paras[i + 2])
            if (
                len(p_before) >= 30
                and p_after
                and (p_before[:30] in p_after or p_after[:30] in p_before)
            ):
                removed += 1
                i += 1
                continue
        out.append(paras[i])
        i += 1
    return "\n\n".join(out), removed


def _to_book_info_text(raw_spec: str, basis: str) -> str:
    if "\n차례:" in raw_spec:
        return raw_spec.strip() + "\n"
    lines = [ln.rstrip() for ln in raw_spec.strip().splitlines() if ln.strip()]
    if not lines:
        return f"책: 미상\n출처: {basis}\n\n차례:\n본문\n"
    first = lines[0]
    book, author = "", ""
    if first.startswith("책:"):
        parts = [p.strip() for p in first.split("|")]
        for p in parts:
            if p.startswith("책:"):
                book = p.partition(":")[2].strip()
            elif p.startswith("저자:"):
                author = p.partition(":")[2].strip()
            elif p.startswith("역자:") and author:
                author += f" (옮긴이: {p.partition(':')[2].strip()})"
        toc_lines = lines[1:]
    else:
        toc_lines = lines

    header = []
    if book:
        header.append(f"책: {book}")
    if author:
        header.append(f"저자: {author}")
    header.append(f"출처: {basis}")
    return "\n".join(header) + "\n\n차례:\n" + "\n".join(toc_lines) + "\n"


def _strip_page_nums_from_info(info_text: str) -> str:
    head, sep, toc = info_text.partition("\n차례:")
    if not sep:
        return info_text
    out_toc = []
    for ln in toc.splitlines():
        if not ln.strip():
            continue
        indent = ln[: len(ln) - len(ln.lstrip(" "))]
        body = ln.strip()
        if body.endswith(" -"):
            out_toc.append(indent + body)
            continue
        cleaned = re.sub(r"\s*(?:\.{2,}|…+|·+)?\s*\d{1,4}\s*$", "", body).strip()
        if re.search(r"\d$", cleaned):
            cleaned += " -"
        if cleaned:
            out_toc.append(indent + cleaned)
    return head + "\n차례:\n" + "\n".join(out_toc) + "\n"


def build_book_info_from_md(stem: str, md_text: str, basis: str) -> str:
    """원본 결과 MD에서 책 제목·저자·기존 차례를 추출해 _책정보 형식으로 변환한다."""
    parts = stem.split("_", 2)
    raw = parts[2] if len(parts) >= 3 else stem
    raw = re.sub(r"[\s_]*(?:20\d{6}|\d{4}\s*\d{2}\s*\d{2}|\d{4}\s*All|내지\s*출력)\s*$", "", raw)
    if "_" in raw:
        title, author = raw.split("_", 1)
    else:
        title, author = raw, ""
    meta = f"책: {title.strip()}"
    if author.strip():
        meta += f" | 저자: {author.strip()}"

    old_toc = ""
    if "# 차례" in md_text[:4000]:
        after_toc = md_text.split("# 차례", 1)[1]
        toc_lines = []
        for ln in after_toc.splitlines()[1:180]:
            s = ln.strip()
            if not s:
                continue
            if s.startswith("- ") or s.startswith("* "):
                toc_lines.append(ln)
            elif toc_lines:
                break
        old_toc = "\n".join(toc_lines)

    lines = []
    for ln in old_toc.splitlines():
        if not ln.strip() or ln.strip() == "# 차례":
            continue
        indent_spaces = len(ln) - len(ln.lstrip(" "))
        body = re.sub(r"^[-*•]\s*", "", ln.strip()).strip()
        if body:
            level_indent = "  " * (indent_spaces // 2)
            if re.search(r"\d$", body) and not re.search(r"\s+\d{1,3}$", body):
                body += " -"
            lines.append(level_indent + body)

    if not lines:
        lines = ["머리말", "본문"]
    return _to_book_info_text(meta + "\n" + "\n".join(lines), basis)


def reprocess_unprocessed_books(
    results_dir: Path | None = None,
    progress_cb: Callable[[int, int, str, str], None] | None = None,
) -> dict:
    """02_결과/ 에 있지만 02_결과/_재처리/ 에 아직 없는 문서를 순차 재처리한다."""
    import reprocess_book as rb
    from core import remake_md, storage_manager

    res_dir = results_dir or paths.RESULTS_DIR
    if res_dir.resolve() != paths.RESULTS_DIR.resolve():     # reprocess_book 이 02_결과 만 읽고 쓴다
        raise ValueError(f"목차 구조화는 02_결과 폴더에서만 할 수 있습니다(고른 폴더: {res_dir})")
    out_dir = res_dir / "_재처리"
    info_dir = out_dir / "_책정보"
    base_file = out_dir / "_점검기준.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    info_dir.mkdir(parents=True, exist_ok=True)

    done = {p.name.removesuffix(".md") for p in out_dir.glob("*.md")}
    candidates = [
        p for p in sorted(res_dir.glob("*.md"))
        if p.name.removesuffix(".md") not in done
        and not remake_md._PARTIAL_RE.search(p.stem)
    ]

    today = datetime.date.today().isoformat()
    processed = []
    for idx, src_path in enumerate(candidates, 1):
        stem = src_path.name.removesuffix(".md")
        if progress_cb:
            progress_cb(idx, len(candidates), src_path.name, f"[01.구조화 재처리] {stem}")

        info_path = info_dir / f"{stem}.txt"
        if not info_path.exists():
            src_text = paths.read_text_safe(src_path)
            has_json = storage_manager.page_file_path(src_path).exists()
            basis = (
                f"원본 PDF 앞쪽 차례(쪽 원문 파일 글자 기준, {today})"
                if has_json
                else f"02_결과 정제본 차례 기준({today})"
            )
            info_text = build_book_info_from_md(stem, src_text, basis)
            paths.write_text_safe(info_path, info_text)
        else:
            info_text = paths.read_text_safe(info_path)

        out_p, rep = rb.reprocess(stem)
        q = rep["quality"]
        if not q["ok"] and q["misplaced"] > 0:
            info_text = _strip_page_nums_from_info(info_text)
            paths.write_text_safe(info_path, info_text)
            if base_file.exists():
                bdata = json.loads(paths.read_text_safe(base_file))
                bdata.pop(stem, None)
                paths.write_text_safe(base_file, json.dumps(bdata, ensure_ascii=False, indent=1))
            out_p, rep = rb.reprocess(stem)
            q = rep["quality"]

        rb.ratchet(stem, q)
        processed.append({"stem": stem, "found": q["found"], "total": q["total"], "ok": q["ok"]})

    return {"total_candidates": len(candidates), "processed": processed}
