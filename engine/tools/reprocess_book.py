"""결과 한 권 순차 개선 — 02_결과 의 결과를 지금 규칙으로 다시 만들어 02_결과/_재처리/ 에 쓴다(원본 결과는 그대로).

입력은 두 가지다(intent 2026-11-10 정제-후처리-통합):
- 쪽 원문 파일(storage/uploads/결과이름_쪽원문.json)이 있는 책 — 1차가 남긴 판독 원문에서 쪽 교정·문장 정제부터
  다시 하고 이어서 재처리한다(후처리 한 단계). OCR 은 다시 하지 않는다.
- 없는 책(2026-11-10 전에 처리한 책) — 결과 MD 본문(remake_md.rebuild 와 같은 경로 — 원문 사본은 쪽 표지 대조에만 쓴다).
책정보 파일 02_결과/_재처리/_책정보/{결과 이름}.txt 가 있으면 그 책·저자·차례를 쓴다 — 원본 스캔 PDF 앞쪽과
인터넷 검색으로 사람이 확인해 적은 정보. 형식:

    책: …
    저자: …
    출처: …(어디서 확인했는지)
    바꾸기: 정규식 => 바꿀 글      ← 이 책에만 맞는 고침(여러 줄 가능, \n = 줄바꿈)

    차례: (아무 설명)
    제1편 자아편
      01. 첫 장 제목 12          ← 들여쓰기 2칸 = 한 단계 아래, 끝 숫자 = 쪽번호
    매뉴얼 30 -                  ← 끝 숫자가 제목의 일부면 ' -' (쪽번호 없음)

사용: venv/Scripts/python.exe tools/reprocess_book.py 20261019_201720_삶의지혜_자아편
     (이름 없이 실행하면 아직 _재처리 에 없는 가장 오래된 결과 하나)
     tools/reprocess_book.py --상태   → 끝난 책 수·하던 책·다음 책(다시 시작 지점)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))

RESULTS = ENGINE.parent / "02_결과"
OUT_DIR = RESULTS / "_재처리"
INFO_DIR = OUT_DIR / "_책정보"
_PAGE_TAIL_RE = re.compile(r'\s*(?:\.{2,}|…+|·+)?\s*(\d{1,4})$')


def read_book_info(path: Path) -> dict:
    """책정보 파일 → {book, author, basis, toc: [{level, title, page}]}. 없는 칸은 빠진다."""
    info: dict = {}
    if not path.exists():
        return info
    head, _, toc = path.read_text(encoding="utf-8").partition("\n차례:")
    for line in head.splitlines():
        key, _, val = line.partition(":")
        key, val = key.strip(), val.strip()
        if val and key in ("책", "저자", "출처"):
            info[{"책": "book", "저자": "author", "출처": "basis"}[key]] = val
        elif val and key == "바꾸기" and " => " in line + " ":   # 이 책에만 맞는 고침(정규식 => 바꿀 글, \n 줄바꿈)
            # 바꿀 글 끝의 띄어쓰기는 살린다('성경의 진리 ' — 뒤 글과 붙지 않게). 바꿀 글이 비면 지우기
            # (줄 끝 '=> ' 의 빈칸이 편집기에서 잘려도 — MBAInaBox 로고 잡음)
            pat, rep = (line.partition(":")[2].lstrip() + " ").split(" => ", 1)
            rep = rep[:-1]
            # '\142.' 는 묶음 1 + '42.' 가 아니라 8진수 글자 'b' 가 된다(IDEAHACKS49) — 숫자가 이어지면 \g<1> 로
            if re.search(r'\\\d\d', rep):
                raise ValueError(f"{path.name} 바꾸기 '{rep}': 묶음 번호 뒤에 숫자가 오면 \\g<1> 꼴로 쓰세요")
            info.setdefault("subs", []).append((pat, rep))
    entries = []
    for line in toc.splitlines()[1:]:
        if not line.strip():
            continue
        if line.rstrip().endswith(" -"):      # 끝 숫자가 제목의 일부('매뉴얼 30 -') — 쪽번호 없음
            entries.append({"level": (len(line) - len(line.lstrip(" "))) // 2 + 1,
                            "title": line.strip()[:-1].strip(), "page": None})
            continue
        m = _PAGE_TAIL_RE.search(line.strip())
        title = line.strip()[:m.start()] if m and not re.fullmatch(r'\d+\.?', line.strip()) else line.strip()
        entries.append({"level": (len(line) - len(line.lstrip(" "))) // 2 + 1, "title": title.strip(),
                        "page": int(m.group(1)) if m else None})
    if entries:
        info["toc"] = entries
    return info


_LOSS_MAX = 0.03     # 본문 한글 글자가 이만큼 넘게 줄면 실패 — 지우는 규칙이 본문까지 지운 것
_PAGE_DRIFT = 0.35   # 제목 자리(문서 줄 비율)와 차례 쪽(마지막 쪽 비율)이 이만큼 넘게 다르면 엉뚱한 자리
_DRIFT_SHARE = 0.2   # 쪽번호 있는 찾은 제목 중 이 비율(최소 2개)을 넘게 엉뚱하면 실패
_SCRIPT_MIN = 200    # 한글이 이만큼은 있어야 한글 손실을 잰다 — 영문 책의 몇 글자 한글은 재지 않는다


def quality(entries: list[dict], src: str, out: str) -> dict:
    """재처리 결과 점검 — 차례 항목이 본문 제목 줄로 섰는지(같은 제목은 차례 순서로 짝지음), 제목 순서가
    차례와 같은지, 본문 한글 글자가 얼마나 줄었는지. ok=False 면 규칙이 무언가를 망가뜨린 것이다.
    반복 사고: 차례 조각 규칙이 진짜 제목 4개를 지움(21세기지식경영), 같은 제목 두 개를 한 줄로 봐 순서가
    뒤엉킴(12년차기획맨), 표 교체가 일반 표 글자를 줄임(2x2Matrix) — 2026-11-07."""
    from core import remake_md, toc_headings
    lines = out.split("\n")
    heads = [(i, l) for i, l in enumerate(lines) if l.startswith("#") and l != "# 차례"]
    used, at = set(), []
    for e in entries:
        k = next((i for i, l in heads if l == toc_headings._heading(e) and i not in used), None)
        at.append(k)
        if k is not None:
            used.add(k)
    ks = [k for k in at if k is not None]
    breaks = sum(1 for a, b in zip(ks, ks[1:]) if b < a)
    # 차례 쪽번호와 본문 속 자리 — 순서는 맞아도 제목이 모두 맨 뒤 주석 속 장 이름 줄에 선 사고(Alianment정렬)
    paged = [(k, e["page"]) for e, k in zip(entries, at) if k is not None and e.get("page")]
    last = max((p for _, p in paged), default=0)
    misplaced = sum(1 for k, p in paged if abs(k / len(lines) - p / last) > _PAGE_DRIFT) if last else 0
    hangul = lambda t, pat="[가-힣]": len(re.findall(pat, remake_md.parse_result(t)[1]))
    before, after, script = hangul(src), hangul(out), "한글"
    k_loss = (before - after) / before if before >= _SCRIPT_MIN else 0.0
    if hangul(src, "[A-Za-z]") > before:   # 영문 책 — 한글만 세면 '0 → 0' 이라 문단이 지워져도 몰랐다(JesusCEO 첫 문단 96곳)
        before, after, script = hangul(src, "[A-Za-z]"), hangul(out, "[A-Za-z]"), "영문"
    loss = (before - after) / before if before else 0.0
    # 영문 인용이 많은 한국어 책(변화의기술)은 영문자가 더 많다 — 한글 손실도 함께 본다
    loss = max(loss, k_loss)
    return {"found": len(ks), "total": len(entries), "order_breaks": breaks, "misplaced": misplaced, "script": script,
            "missing": [e["title"] for e, k in zip(entries, at) if k is None],
            "hangul_before": before, "hangul_after": after, "loss": round(loss, 4),
            "ok": breaks == 0 and loss <= _LOSS_MAX and misplaced <= max(2, len(paged) * _DRIFT_SHARE)}


BASELINE = OUT_DIR / "_점검기준.json"


def ratchet(stem: str, q: dict, path: Path = BASELINE) -> str:
    """책마다 지금까지 가장 많이 세운 제목 수를 기준으로 — 줄면 회귀(규칙을 바꾼 뒤 앞 책들을 다시 돌려 확인).
    반복 사고: 21세기지식경영 48→44, 12년차기획맨 40→39 를 사람이 표를 대조해서야 찾았다(2026-11-07).
    늘면 기준을 올린다. 회귀면 사유 문자열, 아니면 ''."""
    import json
    base = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    best = base.get(stem, {}).get("found", 0)
    if q["found"] < best:
        return f"제목 {best} → {q['found']} 회귀"
    if q["found"] > best or stem not in base:
        base[stem] = {"found": q["found"], "total": q["total"]}
        path.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
    return ""


def next_target() -> str | None:
    done = {p.stem for p in OUT_DIR.glob("*.md")}
    for p in sorted(RESULTS.glob("*.md")):      # 이름 앞 처리 시각 순 = 오래된 것부터
        if p.stem not in done:
            return p.stem
    return None


LOG = ENGINE.parent / "docs" / "순차개선_기록.md"
_ROUND_RE = re.compile(r'^### \d+회 — (.+?) \(\d{4}-\d{2}-\d{2}\)', re.M)


def status(log: Path = LOG) -> dict:
    """어디서 다시 시작할지 — 기록 문서에 회차가 적힌 책은 끝난 책, _재처리 결과는 있는데 회차가 없으면 하던 책
    (규칙 고치기·기록·커밋 전에 멈춤), 그다음은 아직 다시 만들지 않은 가장 오래된 결과."""
    done = _ROUND_RE.findall(log.read_text(encoding="utf-8")) if log.exists() else []
    made = sorted(p.stem for p in OUT_DIR.glob("*.md"))
    return {"done": len(done), "last": done[-1] if done else None,
            "unfinished": [s for s in made if s not in done], "next": next_target(),
            "remaining": sum(1 for p in RESULTS.glob("*.md") if p.stem not in done)}


def refine_from_pages(page_file: Path) -> tuple[str, list, dict]:
    """쪽 원문 파일(1차가 남긴 판독 원문) → (정제본 MD, 쪽들, 파일 머리) — 전체 처리가 1차 직후에 하는 후처리와
    같은 순서: 쪽 교정 → 문장 정제(ocr_gradio._refine) → 조사 자동 교정(일괄 처리와 같은 함수).
    OCR·유료 API 를 부르지 않는다. 정제본이 안 나오면(정제 오류·분량 급감) 사유를 담아 ValueError."""
    import ocr_gradio
    from core import ocr_typos, page_store, typo_suspects
    from core.types import OutputFormat
    pages, meta = page_store.load(page_file)
    logs: list[str] = []
    ocr_gradio._correct_pages(pages, logs=logs)
    gen = ocr_gradio._refine(pages, bool(meta.get("options", {}).get("front_matter")), OutputFormat.MD, logs,
                             {"name": meta.get("source") or page_file.name, "pages": len(pages)})
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        md = stop.value[1]
    if not md:
        raise ValueError(f"{page_file.name}: 정제본을 만들지 못했습니다 — " + " / ".join(l.strip() for l in logs[-3:]))
    with typo_suspects._lock:
        fixed, n = ocr_typos.auto_fix(md)
    return (fixed if n and len(fixed) == len(md) else md), pages, meta


def reprocess(stem: str, src_dir: Path | None = None, out_dir: Path | None = None) -> tuple[Path, dict]:
    """src_dir·out_dir: 02_결과 밖의 책(F:\\…\\01_MD재처리)을 다른 폴더에 만들 때(tools/improve_md.py)."""
    import ocr_gradio
    from core import remake_md, storage_manager, writer
    from core.types import OutputFormat
    src_dir, out_dir = src_dir or RESULTS, out_dir or OUT_DIR
    src = src_dir / f"{stem}.md"
    from core import user_typos
    info = read_book_info(INFO_DIR / f"{stem}.txt")
    # 쪽 원문 파일이 있는 책(2026-11-10 이후 새 공정)은 판독 원문에서 정제부터 다시 한다 — 정제 규칙·사전을 고친 것이
    # 다시 OCR 하지 않아도 반영된다. 없는 책(그 전에 처리한 책)은 지금처럼 02_결과 의 정제본에서 시작한다
    page_file = storage_manager.page_file_path(src)
    page_pages = page_meta = None
    if page_file.exists():
        first, page_pages, page_meta = refine_from_pages(page_file)
    else:
        first = src.read_text(encoding="utf-8")
    text = user_typos.apply(first)[0]   # 결과를 만든 뒤 사전에 늘어난 항목까지
    subs = 0
    for pat, rep in info.get("subs", []):
        text, k = re.subn(pat, rep, text)
        subs += k
    entries, body, note = remake_md.rebuild(text, info.get("toc"))
    raw = remake_md._raw_copy(src)
    pages, name, total = remake_md.read_raw_pages(raw) if raw else (None, "", None)
    if raw is None and page_pages is not None:   # 원문 사본이 없는 책(정제를 끄고 읽은 책) — 쪽 원문 파일에서
        pages = [(p.page_num, writer.place_tables(p.corrected_text, [p])) for p in page_pages if not p.is_blank]
        name, total = page_meta.get("source", ""), page_meta.get("total_pages")
    head = {"name": name or remake_md._STAMP_RE.sub("", stem), "pages": total, "front": body[:5000],
            **{k: info[k] for k in ("book", "author", "basis") if k in info}}
    logs: list[str] = []
    _, md = ocr_gradio._structured_texts(body, {"toc_entries": entries, "toc_note": note}, OutputFormat.MD,
                                         logs, pages, head)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{stem}.md"
    out.write_text(md, encoding="utf-8")
    tables = None
    if out_dir == OUT_DIR and (OUT_DIR / "_표" / f"{stem}.json").exists():   # 지금 엔진으로 다시 뽑은 표가 있으면 바꿔 넣는다(refresh_tables)
        import refresh_tables
        tables = refresh_tables.splice(stem)
        # 새로 넣은 표 칸에도 오타 사전·이 책 고침을 — 칸 글자 OCR 오인식('경행사'·'따고드는', 2x2Matrix)
        md2 = user_typos.apply(out.read_text(encoding="utf-8"))[0]
        for pat, rep in info.get("subs", []):
            md2, k = re.subn(pat, rep, md2)
            subs += k
        out.write_text(md2, encoding="utf-8")
    # 표·도식 보강을 받아 둔 책은 보관분을 다시 끼운다(Gemini 를 다시 부르지 않는다 — intent 2026-12-12 8절 3)
    from core import figure_enrich
    md3, enriched = figure_enrich.apply_cached(out.read_text(encoding="utf-8"), src)
    if enriched["done"]:
        out.write_text(md3, encoding="utf-8")
    q = quality(entries, first, out.read_text(encoding="utf-8"))
    return out, {"note": note, "logs": logs, "book_info": bool(info), "subs": subs, "tables": tables, "quality": q,
                 "enriched": enriched,
                 "from_pages": page_pages is not None}


if __name__ == "__main__":
    if sys.argv[1:] == ["--상태"]:      # 다시 시작 지점(ocr-reprocess 스킬이 맨 먼저 부른다)
        st = status()
        print(f"끝난 책 {st['done']}권 (마지막: {st['last']}) · 남은 책 {st['remaining']}권")
        print("하던 책(회차 기록 없음):", ", ".join(st["unfinished"]) or "없음")
        print("다음 책:", st["next"] or "없음")
        sys.exit(0)
    target = sys.argv[1] if len(sys.argv) > 1 else next_target()
    if not target:
        print("다시 만들 결과가 없습니다")
        sys.exit(0)
    # '.md' 만 뗀다 — Path.stem 은 'TomasJ.Peters' 의 '.Peters' 를 확장자로 보고 잘랐다(InSearchOfExcelence)
    target = Path(target).name.removesuffix(".md")
    path, rep = reprocess(target)
    print(path)
    print("입력:", "쪽 원문 파일(판독 원문에서 정제부터 다시)" if rep["from_pages"] else "02_결과 의 정제본")
    print("책정보 파일:", "있음" if rep["book_info"] else "없음", f"· 이 책 고침 {rep['subs']}곳")
    print(rep["note"])
    if rep["tables"]:
        print("표 다시 넣기:", rep["tables"])
    if rep["enriched"]["done"] or rep["enriched"]["skipped"]:
        print(f"표·도식 보강 다시 끼움: {len(rep['enriched']['done'])}쪽 · 못 끼운 쪽 {rep['enriched']['skipped']}")
    for line in rep["logs"]:
        print(line)
    q = rep["quality"]
    print(f"점검: 제목 {q['found']}/{q['total']} · 순서 어긋남 {q['order_breaks']} · 쪽과 먼 제목 {q['misplaced']} · "
          f"본문 {q['script']} {q['hangul_before']:,} → {q['hangul_after']:,} ({-q['loss']:+.1%})")
    regress = ratchet(target, q)
    if not q["ok"] or regress:
        print("⚠ 불합격 —", regress or "제목 순서가 차례와 다르거나, 제목이 차례 쪽과 먼 자리에 섰거나, 본문 한글이 3% 넘게 줄었다",
              "· 방금 바꾼 규칙부터 의심할 것")
        sys.exit(2)
