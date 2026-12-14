"""표·도식 보강을 Gemini API 대신 Antigravity(구독)로 — 책별로 대상 쪽을 원본 PDF 에서 쪽 그림으로 떠서 묶어 보내고,
받은 글을 쪽별로 나눠 합격 검사 뒤 보관분에 넣고 그 책에 다시 끼운다(2026-12-13 사용자 결정).

  묶음   = 한 책의 보낼 쪽을 --size 쪽씩(책을 섞지 않는다 — 끼울 때 답 파일 1개 = 책 1권)
  작업   = 02_결과/_재처리/_표도식_AG/{책}/NN_pN.png(쪽 그림) · NN.json(묶음 쪽 = 원본 쪽 번호) · NN.md(받은 답)
           답 파일이 있는 묶음은 다시 보내지 않는다 — 멈춘 곳에서 이어서 한다
  검사   = 쪽마다 figure_enrich.check(글자 분량·읽은 글자와의 일치) — 불합격 쪽은 한 쪽씩 한 번 더 보낸다
  끼우기 = 합격 쪽만 보관분(figure_enrich 와 같은 JSON)에 넣고 figure_enrich.resplice — 고치기 전 사본은 _백업
  보관분 = 02_결과 밖의 책(F:\\…\\00_MD재처리)도 이 프로그램의 02_결과/_재처리/_표도식 에 둔다

쪽 그림이 Antigravity(구글)로 나간다 — Gemini API 보강과 같은 범위. Antigravity 앱이 켜져 있어야 한다.

  python tools/agy_enrich.py <폴더|결과.md ...> [--size 10] [--model pro] [--books N] [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))

from core import figure_enrich as fe  # noqa: E402

ROOT = ENGINE.parent
RESULTS = ROOT / "02_결과"
WORK = RESULTS / "_재처리" / "_표도식_AG"
IMG_ROOT = Path(tempfile.gettempdir()) / "ocr_agy"
AGY = Path(os.environ.get("AGY_PATH", Path.home() / ".claude" / "skills" / "antigravity-ask" / "agy.py"))
_ID_RE = re.compile(r'^=== *p(\d+) *===\s*$', re.M)


def bundles(send: list[int], size: int) -> list[list[int]]:
    return [send[i:i + size] for i in range(0, len(send), size)]


def prompt(images: dict[int, Path], nos: list[int], hints: dict[int, str]) -> str:
    """쪽 그림 파일을 하나씩 열게 한다 — 묶음 PDF(4.8MB)는 에이전트가 열다 10분 넘게 멈췄다(2026-12-13),
    그림 파일은 시범 20쪽 모두 열었다."""
    head = (f"아래 이미지 파일 {len(nos)}개를 하나씩 열어 보고(그 밖의 명령 실행·파일 수정은 하지 마세요) 각 쪽을 "
            f"Markdown 으로 옮겨 주세요. 쪽마다 맨 앞에 `=== 쪽 ID ===` 한 줄을 쓰고 그 아래에 그 쪽 내용만 씁니다. "
            f"모든 쪽을 빠짐없이, 순서대로 옮깁니다.\n")
    body = "".join(f"\n--- 쪽 ID: p{n} ---\n이미지: {images[n]}\n다른 프로그램이 읽은 글자(순서가 섞였을 수 있음):\n"
                   f"{hints[n]}\n" for n in nos)
    return head + body + "\n규칙:" + fe.PROMPT.split("규칙:", 1)[1]


def split_answer(text: str, nos: list[int]) -> dict[int, str]:
    """받은 글 → {원본 쪽 번호: 그 쪽 글}. 묶음에 없는 번호·빈 쪽은 버린다."""
    text = re.sub(r'\n\[conversation:[^\]]*\]\s*$', '', text.strip())
    parts = _ID_RE.split(text)
    got = {}
    for i in range(1, len(parts) - 1, 2):
        n, body = int(parts[i]), fe._unfence(parts[i + 1])
        if n in nos and body:
            got[n] = body
    return got


WAIT_MIN = 60     # 묶음 하나의 답을 기다리는 시간(분) — agy.py ask 는 10분에서 끊는다


def _agy():
    import importlib.util
    spec = importlib.util.spec_from_file_location("agy", AGY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MAX_PROMPT = 30000  # 질문 글자 수 상한 — agentapi 는 질문을 명령줄 인자로 받아 32,767자를 넘으면 WinError 206
CONV_PAGES = 60  # 대화창 하나에 이어 보낼 쪽 수 — 넘으면 새 대화(대화가 길수록 매 질문이 앞 그림까지 다시 읽어 한도를 빨리 쓴다)
_CONV = {"id": None, "pages": 0}
_FOLLOW = "앞에서 옮긴 쪽은 다시 쓰지 말고, 이번 메시지의 쪽만 같은 형식으로 옮겨 주세요.\n\n"


def ask_agy(prompt_file: Path, model: str) -> str:
    """Antigravity 에 묻고 답 글을 돌려준다(agy.py 의 통로·완료 판정을 그대로 쓰고 기다리는 시간만 늘린다).
    대화창은 CONV_PAGES 쪽까지 이어 쓴다(사용자 요청 2026-12-13 — 묶음마다 창이 생기던 것).
    앱이 꺼져 있거나 시간 안에 답이 없으면 RuntimeError — 그 대화는 버리고 다음엔 새 대화로."""
    agy = _agy()
    text = prompt_file.read_text(encoding="utf-8")
    pages = text.count("--- 쪽 ID:") or 1
    conv, base = _CONV["id"], 0
    if conv and _CONV["pages"] + pages > CONV_PAGES:
        conv = None
    try:
        if conv:
            s, _ = agy.steps(conv)
            base = len(s or [])
            agy.agentapi("send-message", conv, _FOLLOW + text)
        else:
            out = json.loads(agy.agentapi("new-conversation", f"--model={model}", "--title=OCR 표·도식 보강",
                                          "--", agy.ADVISOR_NOTE + text))
            conv = out["response"]["newConversation"]["conversationId"]
            _CONV.update(id=conv, pages=0)
    except SystemExit as e:
        _CONV.update(id=None, pages=0)
        raise RuntimeError(str(e)) from None
    deadline = time.time() + WAIT_MIN * 60
    while time.time() < deadline:
        time.sleep(3)
        reply = agy.reply_if_done(conv, base, base > 0, time.time())
        if reply:
            _CONV["pages"] += pages
            return reply + f"\n\n[conversation: {conv}]"
    _CONV.update(id=None, pages=0)
    raise RuntimeError(f"{WAIT_MIN}분 안에 답이 없음 [conversation: {conv}]")


def _save_images(src: Path, nos: list[int], work: Path, name: str) -> dict[int, Path]:
    """쪽 그림은 임시 폴더에 — 프로젝트 폴더 안의 그림은 에이전트가 열다 멈췄다(2026-12-13 두 번),
    임시 폴더 그림은 시범 20쪽 모두 열었다."""
    d = IMG_ROOT / work.name
    d.mkdir(parents=True, exist_ok=True)
    imgs = {}
    for n in nos:
        p = d / f"{name}_p{n}.png"
        if not p.exists():
            fe._render(src, n).save(p)
        imgs[n] = p
    return imgs


def _send(work: Path, name: str, src: Path, nos: list[int], hints: dict, ask, model: str) -> dict[int, str]:
    """묶음 하나 — 답 파일이 있고 같은 쪽이면 다시 보내지 않는다."""
    man, ans = work / f"{name}.json", work / f"{name}.md"
    if not (ans.exists() and man.exists() and json.loads(man.read_text(encoding="utf-8")) == nos):
        imgs = _save_images(src, nos, work, name)
        text = prompt(imgs, nos, hints)
        if len(text) > MAX_PROMPT and len(nos) > 1:   # 명령줄 한계 — 반으로 나눠 보낸다
            h = len(nos) // 2
            return {**_send(work, f"{name}a", src, nos[:h], hints, ask, model),
                    **_send(work, f"{name}b", src, nos[h:], hints, ask, model)}
        q = work / f"{name}_질문.md"
        q.write_text(text, encoding="utf-8")
        man.write_text(json.dumps(nos), encoding="utf-8")
        ans.write_text(ask(q, model), encoding="utf-8")
    return split_answer(ans.read_text(encoding="utf-8"), nos)


def run_book(md: Path, size: int = 10, model: str = "flash", ask=ask_agy, work_root: Path = WORK,
             backup_dir: Path | None = None, dry_run: bool = False) -> dict:
    """한 권 → {책, 보낼, 묶음, 합격, 불합격{쪽: 사유}, 상태}. ask 오류는 위로 던진다(남은 책을 멈춘다)."""
    row = {"책": md.name, "보낼": 0, "묶음": 0, "합격": 0, "불합격": {}, "상태": ""}
    pages, meta, skip = fe._load(md)
    if skip:
        row["상태"] = f"건너뜀 — {skip}"
        return row
    _, send = fe.pages_to_send(md, pages)
    row["보낼"], row["묶음"] = len(send), len(bundles(send, size))
    src = fe.find_pdf(md, meta) if send else None
    if send and src is None:
        row["상태"] = "건너뜀 — 원본 PDF 를 찾지 못함"
        return row
    if dry_run or not send:
        row["상태"] = "시험(보내지 않음)" if dry_run else "보낼 쪽 없음"
        return row
    work = work_root / md.stem
    work.mkdir(parents=True, exist_ok=True)
    by = {p.page_num: p for p in pages}
    hints = {n: fe.hints_of(by[n]) for n in send}
    cache = fe._read_cache(md)

    def take(got: dict[int, str], nos: list[int]) -> list[int]:
        bad = []
        for n in nos:
            why = fe.check(got[n], hints[n]) if n in got else "답에 이 쪽이 없음"
            if why:
                row["불합격"][n] = why
                bad.append(n)
            else:
                cache[str(n)] = {"md": got[n]}
                row["불합격"].pop(n, None)
        fe._write_cache(md, cache)               # 묶음마다 — 도중에 멈춰도 받은 쪽은 남는다
        return bad

    bad = []
    for i, nos in enumerate(bundles(send, size), 1):
        bad += take(_send(work, f"{i:02d}", src, nos, hints, ask, model), nos)
    for n in bad:                                 # 불합격 쪽은 한 쪽씩 한 번 더
        take(_send(work, f"재_{n}", src, [n], hints, ask, model), [n])
    row["합격"] = row["보낼"] - len(row["불합격"])
    rep = fe.resplice(md, backup_dir)
    row["상태"] = f"끼움 {len(rep['done'])}쪽" + (f" · 못 끼움 {len(rep['skipped'])}쪽" if rep["skipped"] else "")
    return row


# ── 대시보드 연계(2026-12-13) — 버튼은 이 도구를 따로 도는 프로그램으로 띄운다(화면을 닫아도 계속 돈다) ──
STATE = ROOT / "_백업" / "표보강_AG_실행중.json"     # {pid, log, total, paths}
_ROW_RE = re.compile(r'— 보낼 (\d+)쪽 · 묶음 \d+ · 합격 (\d+) · 불합격 (\d+) · ')


def _alive(pid: int) -> bool:
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259                        # STILL_ACTIVE


def _state() -> dict | None:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def running() -> dict | None:
    s = _state()
    return s if s and _alive(s["pid"]) else None


def _count_books(paths) -> int:
    return sum(len(list(Path(p).glob("*.md"))) if Path(p).is_dir() else 1 for p in paths)


def launch(paths: list[str], size: int = 30, model: str = "flash") -> str:
    if (s := running()):
        return f"이미 실행 중입니다(PID {s['pid']}) — 끝난 뒤 다시 누르세요."
    paths = [p for p in paths if Path(p).exists()]
    if not paths:
        return "폴더를 찾을 수 없습니다."
    log = ROOT / "_백업" / f"표보강_AG_실행로그_{time.strftime('%Y%m%d_%H%M%S')}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w", encoding="utf-8") as out:
        p = subprocess.Popen([sys.executable, "-X", "utf8", "-u", str(Path(__file__)), *paths,
                              "--size", str(size), "--model", model],
                             cwd=ROOT, stdout=out, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
                             | subprocess.CREATE_NEW_PROCESS_GROUP)
    STATE.write_text(json.dumps({"pid": p.pid, "log": str(log), "total": _count_books(paths), "paths": paths},
                                ensure_ascii=False), encoding="utf-8")
    return f"시작했습니다(PID {p.pid}) — 화면을 닫아도 계속 돌고, 멈춰도 다시 누르면 이어서 합니다."


def progress_of(log: Path, total: int) -> dict:
    p = {"끝난 책": 0, "전체 책": total, "보낸 책": 0, "보낸 쪽": 0, "합격": 0, "불합격": 0, "오류": 0, "마지막": ""}
    try:
        lines = Path(log).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return p
    for l in lines:
        if (m := _ROW_RE.search(l)):
            p["끝난 책"] += 1
            sent = int(m.group(1))
            p["보낸 책"] += sent > 0
            p["보낸 쪽"] += sent
            p["합격"] += int(m.group(2))
            p["불합격"] += int(m.group(3))
        elif "— 오류(" in l:
            p["오류"] += 1
    p["마지막"] = next((l for l in reversed(lines) if l.strip()), "")
    return p


def status_text() -> str:
    """대시보드 진행 표(마지막 실행 기준)."""
    s = _state()
    if not s:
        return "Antigravity 보강을 아직 실행하지 않았습니다."
    p = progress_of(Path(s["log"]), s.get("total", 0))
    state = f"실행 중(PID {s['pid']})" if _alive(s["pid"]) else "멈춤 또는 끝남 — 다시 누르면 이어서 합니다"
    rows = "".join(f"<tr><td>{k}</td><td>{p[k]:,}</td></tr>" for k in ("끝난 책", "전체 책", "보낸 책", "보낸 쪽",
                                                                        "합격", "불합격", "오류"))
    import html as _h
    return (f"<b>{state}</b><table>{rows}</table>"
            f"<div style='font-size:12px;opacity:.75'>최근: {_h.escape(p['마지막'][:160])}<br>로그: {_h.escape(s['log'])}</div>")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--size", type=int, default=10, help="묶음 하나의 쪽 수")
    ap.add_argument("--model", default="flash", help="flash_lite|flash|pro — 한도를 넘지 않게 기본은 flash")
    ap.add_argument("--retries", type=int, default=3, help="책 하나의 시도 횟수")
    ap.add_argument("--rest", type=int, default=5, help="오류 뒤 쉬는 분")
    ap.add_argument("--books", type=int, default=0, help="앞에서부터 이만큼만(0 = 전부)")
    ap.add_argument("--dry-run", action="store_true", help="묶음만 세고 보내지 않는다")
    ap.add_argument("--wait", type=int, default=WAIT_MIN, help="묶음 하나의 답을 기다리는 분")
    ap.add_argument("--conv-pages", type=int, default=CONV_PAGES, help="대화창 하나에 이어 보낼 쪽 수")
    a = ap.parse_args(argv)
    globals()["WAIT_MIN"] = a.wait
    globals()["CONV_PAGES"] = a.conv_pages
    mds = []
    for p in map(Path, a.paths):
        mds += sorted(p.glob("*.md")) if p.is_dir() else [p]
    if any(m.parent.resolve() != RESULTS.resolve() for m in mds):
        fe.CACHE_DIR = RESULTS / "_재처리" / "_표도식"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = ROOT / "_백업" / f"표보강_AG_{stamp}"
    rows, done = [], 0
    for md in mds:
        if a.books and done >= a.books:
            break
        t0 = time.time()
        row = None
        for attempt in range(1, a.retries + 1):    # 끝까지 — 실패한 책은 쉬었다 다시, 그래도 안 되면 적고 다음 책
            try:
                row = run_book(md, a.size, a.model, backup_dir=backup, dry_run=a.dry_run)
                break
            except Exception as e:  # noqa: BLE001 — Antigravity 오류·시간 초과·한도: 받은 묶음은 남아 다음 시도가 이어 한다
                print(f"{md.name[:50]} — 오류({attempt}/{a.retries}): {str(e)[:200]}", flush=True)
                if attempt < a.retries:
                    time.sleep(a.rest * 60)
        if row is None:
            row = {"책": md.name, "보낼": 0, "묶음": 0, "합격": 0, "불합격": {}, "상태": "실패 — 다시 실행하면 이어서 한다"}
        done += bool(row["보낼"]) and not row["상태"].startswith("건너뜀")
        row["초"] = round(time.time() - t0)
        rows.append(row)
        print(f"{md.name[:50]} — 보낼 {row['보낼']}쪽 · 묶음 {row['묶음']} · 합격 {row['합격']} · "
              f"불합격 {len(row['불합격'])} · {row['상태']} · {row['초']}초", flush=True)
    backup.mkdir(parents=True, exist_ok=True)
    out = backup / "보고.csv"
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["책", "보낼 쪽", "묶음", "합격", "불합격", "상태", "초"])
        for r in rows:
            w.writerow([r["책"], r["보낼"], r["묶음"], r["합격"],
                        "; ".join(f"{k}:{v}" for k, v in r["불합격"].items()), r["상태"], r.get("초", "")])
    print(f"합계 — 책 {len(rows)}권 · 보낼 {sum(r['보낼'] for r in rows)}쪽 · 묶음 {sum(r['묶음'] for r in rows)} · "
          f"합격 {sum(r['합격'] for r in rows)} · 보고 {out}")
    bad = sum(len(r["불합격"]) for r in rows)
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
