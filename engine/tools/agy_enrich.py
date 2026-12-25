"""표·도식 보강 — Antigravity(구독)로 책별로 대상 쪽을 원본 PDF 에서 쪽 그림으로 떠서 묶어 보내고,
받은 글을 쪽별로 나눠 합격 검사 뒤 보관분에 넣고 그 책에 다시 끼운다(2026-12-13). 보강은 이 길 하나다(2026-12-19
사용자 결정 — Gemini API 보강은 없앴다).

  묶음   = 한 책의 보낼 쪽을 --size 쪽씩(책을 섞지 않는다 — 끼울 때 답 파일 1개 = 책 1권)
  작업   = 02_결과/_재처리/_표도식_AG/{책}/NN.json(묶음 쪽 = 원본 쪽 번호) · NN.md(받은 답)
           책을 시작할 때 이 폴더의 답을 모두 다시 읽는다 — 받아 둔 쪽은 다시 보내지 않는다
  모델   = auto: 모든 쪽을 싼 모델로 받고, 도식이 있는 쪽과 불합격 쪽만 정밀 모델로 다시 받는다
           (정답 세트 16쪽 실측 2026-12-19 — MODELS 주석)
  검사   = 쪽마다 figure_enrich.check(글자 분량·읽은 글자와의 일치) — 불합격 쪽은 한 쪽씩 한 번 더 보낸다
  끼우기 = 합격 쪽만 보관분(figure_enrich 와 같은 JSON)에 넣고 figure_enrich.resplice — 고치기 전 사본은 _백업
  보관분 = 02_결과 밖의 책도 이 프로그램의 02_결과/_재처리/_표도식 에 둔다
  제어   = _백업/표보강_AG_제어.txt 에 pause·stop — 묶음 사이에서 멈춘다(대시보드의 일시 멈춤·중지 버튼)

쪽 그림 전체(본문 포함)가 Antigravity(구글)로 나간다. Antigravity 앱이 켜져 있어야 한다.

  python tools/agy_enrich.py <폴더|결과.md ...> [--size 5] [--model auto] [--out 폴더] [--books N] [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import functools
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))

from core import figure_enrich as fe, layout_detect  # noqa: E402

ROOT = ENGINE.parent
RESULTS = ROOT / "02_결과"
WORK = RESULTS / "_재처리" / "_표도식_AG"
IMG_ROOT = Path(tempfile.gettempdir()) / "ocr_agy"
AGY = Path(os.environ.get("AGY_PATH", Path.home() / ".claude" / "skills" / "antigravity-ask" / "agy.py"))
# 모델이 '=== p12 ===' 대신 '=== 쪽 ID: p12 ===' 로 쓰기도 한다 — 앞의 것만 받아 멀쩡한 답 765쪽을 버렸다(2026-12-19)
_ID_RE = re.compile(r'^[#* \t]*={3,} *(?:쪽 *)?(?:ID *)?:? *p(\d+) *(?:도식)? *={3,}[* \t]*$', re.M)

# 정답 세트 16쪽(무역실무) 실측 2026-12-19 — 글자 / 표 행 / 도식 연결선 / 출력 토큰
#   flash_lite            96% / 80% / 29% / 1.1만  → 도식을 못 옮겨 고르지 못하게 뺐다
#   gemini-3.8-flash-low  100% / 98% / 85% / 1.1만
#   flash(=3.8 medium)    99.7% / 100% / 99% / 5.9만
#   auto                  99.9% / 98% / 96% — 도식 쪽(받은 쪽의 10%)만 medium
LOW, HIGH = "gemini-3.8-flash-low", "flash"
MODELS = {"auto": "자동 — 표·본문은 절약 모델, 도식 쪽만 정밀 모델(권장)",
          LOW: "절약 — Flash 낮음(가장 적게 씀)",
          HIGH: "정밀 — Flash 중간(전부 정밀, 약 5배 씀)"}

RULES = """
- 쪽에 있는 글자를 빠짐없이, 그대로 옮깁니다. 요약·설명·내용 추가를 하지 않습니다.
- 쪽 위아래의 쪽 번호와 머리글·꼬리글(되풀이되는 책 제목·장 제목)은 적지 않습니다.
- 본문 문단은 문단 그대로 적습니다. 쪽 첫머리·끝에서 잘린 문장은 잘린 그대로 둡니다.
- 표는 칸 구조를 살립니다. 여러 행·열에 걸친 칸(병합 칸)이 있으면 HTML <table> 로 rowspan·colspan 을 써서 적고, 없으면 Markdown 표로 적습니다.
- 가로축·세로축으로 칸을 나눈 그림(매트릭스)은 도식이 아니라 표로 적습니다. 축 이름과 눈금은 머리 행과 첫 열에 넣습니다.
- 막대·선·원 그래프는 제목·축 이름·범례와 그림에 적힌 값만 표로 적습니다. 눈으로 어림한 값은 적지 않습니다.
- 도식(절차도·관계도·조직도)은 그 자리에 아래 두 부분으로 적습니다. 그림 파일 링크는 넣지 않습니다.

[도식]
(구조를 글자로 그립니다. 흐름은 → 또는 ↓, 갈래는 ├─ └─. 상자 테두리(┌ ┐ │ └ ┘)는 그리지 않고 상자 안 글자만 적습니다. 한 상자 안에 여러 줄로 나뉜 글자는 한 줄로 합칩니다. 선 위에 적힌 글자도 그림 안에 넣습니다.)

[연결]
(그림에 실제로 그려진 화살표·연결선마다 한 줄씩 `출발 상자 글자 -> 도착 상자 글자`. 화살표 머리가 가리키는 쪽이 도착. 양방향이면 두 줄. 머리가 없는 선은 선 위 글자의 뜻에 맞추고, 알 수 없으면 위→아래, 왼쪽→오른쪽. 선 위에 글자가 있으면 줄 끝에 ` : 글자`.)

- 상자·선으로 이어진 그림만 도식으로 적습니다. 본문이나 표 옆에 낱개로 놓인 화살표·기호는 도식이 아닙니다.
- 사진·장식 그림은 건너뛰되, 그림 안에 적힌 글자는 그 자리에 한 줄씩 적습니다.
- Markdown 본문만 출력하고 다른 말은 쓰지 않습니다."""

# 질문 맨 끝에 둔다 — 머리의 '명령 실행 금지'만으로는 그림을 몇 장 열다 말고 파일 목록 명령을 불러 멈췄다.
# 같은 묶음 실측(2026-12-19, 절약 모델): 전 0/3 → 이 글 + 10쪽 1/3 → 이 글 + 5쪽 6/6
SIZE = 5          # 묶음 하나의 쪽 수
NO_COMMAND = """

도구는 이미지를 여는 read_file 하나만 씁니다. 위에 적은 이미지 파일은 모두 있습니다 — 파일 목록 보기나 확인은 필요 없습니다. \
명령 실행(run_command)은 이 환경에서 끝나지 않아 작업이 통째로 멈춥니다. \
이미지를 적힌 경로 그대로 read_file 로 열어 {n}개를 모두 연 뒤, 곧바로 답을 글로 쓰세요."""


# ── 멈춤·중지 ────────────────────────────────────────────────────────────────
CONTROL = ROOT / "_백업" / "표보강_AG_제어.txt"     # 비었거나 없음 = 계속 · pause · stop
STOP = threading.Event()     # ① 처리하기에서 이어 돌 때의 '처리 중단'(같은 프로그램 안에서 돈다)
_WORKER = False              # 따로 도는 프로그램일 때만 제어 파일을 본다


class Stopped(Exception):
    """사용자가 중지했다 — 받은 쪽은 남아 있어 다시 실행하면 이어서 한다."""


def _control() -> str:
    try:
        return CONTROL.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _stop_asked() -> bool:
    return STOP.is_set() or (_WORKER and _control() == "stop")


def gate() -> None:
    """묶음을 보내기 전마다 — 일시 멈춤이면 풀릴 때까지 기다리고, 중지면 Stopped."""
    paused = False
    while not _stop_asked():
        if not (_WORKER and _control() == "pause"):
            if paused:
                print("[다시 시작]", flush=True)
            return
        if not paused:
            print("[일시 멈춤]", flush=True)
            paused = True
        time.sleep(1)
    raise Stopped


def bundles(send: list[int], size: int) -> list[list[int]]:
    return [send[i:i + size] for i in range(0, len(send), size)]


def prompt(images: dict[int, Path], nos: list[int], hints: dict[int, str]) -> str:
    """쪽 표지에 '도식' 을 따로 적게 해야 절약 모델이 도식을 줄글로 풀지 않는다 — 없을 때 9쪽 중 5쪽까지 놓쳤고,
    적게 하니 네 번 모두 9쪽을 찾고 오탐이 없었다(정답 세트 2026-12-19).
    쪽 그림 파일을 하나씩 열게 한다 — 묶음 PDF(4.8MB)는 에이전트가 열다 10분 넘게 멈췄다(2026-12-13),
    그림 파일은 시범 20쪽 모두 열었다."""
    head = (f"아래 이미지 파일 {len(nos)}개를 하나씩 열어 보고(그 밖의 명령 실행·파일 수정은 하지 마세요) 각 쪽을 "
            f"Markdown 으로 옮겨 주세요. 쪽마다 맨 앞에 그 쪽 ID 를 `=== p{nos[0]} ===` 꼴로 한 줄 쓰고(상자·칸·그림이 "
            f"화살표나 선으로 이어진 곳이 하나라도 있는 쪽은 `=== p{nos[0]} 도식 ===` 꼴로) 그 아래에 그 쪽 내용만 씁니다. 모든 쪽을 빠짐없이, 순서대로 옮깁니다.\n")
    body = "".join(f"\n--- 쪽 ID: p{n} ---\n이미지: {images[n]}\n다른 프로그램이 읽은 글자(순서가 섞였을 수 있음):\n"
                   f"{hints[n]}\n" for n in nos)
    return head + body + "\n규칙:" + RULES + NO_COMMAND.format(n=len(nos))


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

HUNG_MIN = 2      # 그림을 열다 이만큼 조용하면 멈춘 대화(보통 몇 초). 명령(run_command)은 기다리지 않고 바로 버린다 — 앱이 실행을
                  # 시작하지도 않고 붙잡아 139번 모두 1~17분 걸렸다(2026-12-19). 글을 쓰는 동안도 몇 분씩 조용하므로 조용한 것만으로는 버리지 않는다


def _agy():
    import importlib.util
    spec = importlib.util.spec_from_file_location("agy", AGY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # agy.py 는 묻고 답할 때마다 language_server.exe(콘솔 프로그램)를 부른다 — 창을 만들지 않게
    mod.subprocess = types.SimpleNamespace(run=functools.partial(subprocess.run, creationflags=subprocess.CREATE_NO_WINDOW))
    return mod


def ready() -> str:
    """Antigravity 앱에 보낼 수 있는가 — 되면 '', 아니면 까닭(화면에 그대로 보인다)."""
    if not AGY.exists():
        return f"antigravity-ask 스킬이 없습니다({AGY})."
    hubs = sorted((_agy().AG / "daemon").glob("hub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    try:
        if hubs and _alive(json.loads(hubs[0].read_text(encoding="utf-8"))["pid"]):
            return ""
    except (OSError, ValueError, KeyError):
        pass
    return "Antigravity 앱이 꺼져 있습니다 — 앱을 연 뒤 다시 누르세요."


MAX_PROMPT = 30000  # 질문 글자 수 상한 — agentapi 는 질문을 명령줄 인자로 받아 32,767자를 넘으면 WinError 206
MAX_BYTES = 45000   # 이어 보내는 질문은 약 49,300바이트에서 앱이 뒤를 잘라 버린다 — 잘린 쪽을 찾느라 에이전트가 명령을 수십 번 돌렸다
CONV_PAGES = 30  # 대화창 하나에 이어 보낼 쪽 수 — 대화가 길수록 매 질문이 앞 그림까지 다시 읽는다(60쪽일 때 쪽당 8.5만 토큰)
_CONV: dict[str, dict] = {}     # 모델 → {id, pages} — 이어 보내기는 모델을 바꾸지 못해 모델마다 대화창을 따로 쓴다
_FOLLOW = "앞에서 옮긴 쪽은 다시 쓰지 말고, 이번 메시지의 쪽만 같은 형식으로 옮겨 주세요.\n\n"


def _archive(agy, conv: str) -> None:
    """대화를 앱의 '보관'으로 옮긴다 — 목록이 OCR 대화로 뒤덮이지 않고(사용자 요청 2026-12-19), 멈춘 대화는 그 자리에서 풀린다.
    보관해도 이어 보낼 수 있다. 만들자마자 보관하면 답이 끊기므로 답을 받았거나 버릴 때만 부른다. 실패해도 답은 살린다."""
    try:
        hub = json.loads(max((agy.AG / "daemon").glob("hub_*.json"), key=lambda p: p.stat().st_mtime).read_text(encoding="utf-8"))
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{hub['httpPort']}/product.v1.ConversationService/UpdateConversation",
            json.dumps({"conversationId": conv, "annotations": {"archived": True}}).encode(),
            {"Content-Type": "application/json", "Connect-Protocol-Version": "1",
             "x-antigravity-csrf-token": hub["csrfToken"]}), timeout=20).close()
    except (OSError, ValueError, KeyError) as e:
        print(f"  대화 보관 실패(답에는 영향 없음): {type(e).__name__}")


def ask_agy(prompt_file: Path, model: str, again: bool = True) -> str:
    """Antigravity 에 묻고 답 글을 돌려준다(agy.py 의 통로·완료 판정을 그대로 쓰고 기다리는 시간만 늘린다).
    대화창은 CONV_PAGES 쪽까지 이어 쓴다(사용자 요청 2026-12-13 — 묶음마다 창이 생기던 것).
    앱이 꺼져 있거나 시간 안에 답이 없으면 RuntimeError — 그 대화는 버리고 다음엔 새 대화로.
    명령을 부르거나 그림을 열다 멈춘 대화는 버리고 새 대화로 한 번 더 보낸다. 끝난 대화·버린 대화는 보관한다."""
    agy = _agy()
    text = prompt_file.read_text(encoding="utf-8")
    pages = text.count("--- 쪽 ID:") or 1
    mine = _CONV.get(model) or {"id": None, "pages": 0}
    conv, base = mine["id"], 0
    if conv and mine["pages"] + pages > CONV_PAGES:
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
            mine = _CONV[model] = {"id": conv, "pages": 0}
    except SystemExit as e:
        _CONV.pop(model, None)
        raise RuntimeError(str(e)) from None
    sent = time.time()
    deadline = sent + WAIT_MIN * 60
    while time.time() < deadline:
        if _stop_asked():          # 보낸 묶음은 버린다 — 다음에 새 대화로 다시 보낸다
            _CONV.pop(model, None)
            _archive(agy, conv)
            raise Stopped
        time.sleep(3)
        s, mtime = agy.steps(conv)
        tools = [t.get("name") for t in (s[-1].get("tool_calls") or [])] if s else []
        if "run_command" in tools or (tools and time.time() - max(mtime, sent) > HUNG_MIN * 60):
            _CONV.pop(model, None)
            _archive(agy, conv)
            if again:
                return ask_agy(prompt_file, model, again=False)
            raise RuntimeError(f"Antigravity 가 명령을 부르고 멈춤(두 번) [conversation: {conv}]")
        reply = None if tools else agy.reply_if_done(conv, base, base > 0, time.time())
        if reply:
            mine["pages"] += pages
            _archive(agy, conv)
            return reply + f"\n\n[conversation: {conv}]"
    _CONV.pop(model, None)
    _archive(agy, conv)
    raise RuntimeError(f"{WAIT_MIN}분 안에 답이 없음 [conversation: {conv}]")


def page_map(src: Path, total: int) -> dict[int, int] | None:
    """{OCR 때의 쪽 번호: 지금 PDF 의 쪽 번호} — OCR 뒤 PDF중복제거기로 간지·중복 쪽을 지운 책은 뒤 쪽이 앞으로 밀린다.
    지운 쪽은 빠진다. 제거기가 남긴 기록으로 지금 쪽수까지 이어지지 않으면 None(짐작하지 않는다)."""
    now = fe.page_count(src)
    total = total or now
    left = list(range(1, total + 1))
    if total != now:
        for tsv in sorted({*src.parent.glob("_백업/*/중복페이지_제거기록.tsv"),
                           *(ROOT / "_백업").glob("*/중복페이지_제거기록.tsv")}, key=lambda p: p.parent.name):
            with open(tsv, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f, delimiter="\t"):
                    if r["파일"] == src.name and int(r["원본쪽수"]) == len(left) > now:
                        gone = {int(n) for n in r["삭제한쪽(원본기준)"].split(",") if n}
                        left = [n for i, n in enumerate(left, 1) if i not in gone]
    if len(left) == now:
        return {n: i for i, n in enumerate(left, 1)}
    # 기록이 없는 책 — 쪽 글자를 대조해 확인해 둔 것이 있으면 쓴다(확인 못 한 쪽은 빠져 있다)
    d = fe._read_json(RESULTS / "_재처리" / "_표도식" / "_쪽맞춤" / f"{src.stem}.json") or {}
    return {int(n): i for n, i in d["at"].items()} if (d.get("total"), d.get("now")) == (total, now) else None


def _save_images(src: Path, nos: list[int], work: Path, name: str, at: dict[int, int]) -> dict[int, Path]:
    """쪽 그림은 임시 폴더에 — 프로젝트 폴더 안의 그림은 에이전트가 열다 멈췄다(2026-12-13 두 번),
    임시 폴더 그림은 시범 20쪽 모두 열었다."""
    d = IMG_ROOT / work.name
    d.mkdir(parents=True, exist_ok=True)
    imgs = {}
    for n in nos:
        m = at.get(n, n)
        p = d / (f"{name}_p{n}.png" if m == n else f"{name}_p{n}_PDF{m}.png")
        if not p.exists():
            fe._render(src, m).save(p)
        imgs[n] = p
    return imgs


def _send(work: Path, name: str, src: Path, nos: list[int], hints: dict, ask, model: str,
          at: dict[int, int] | None = None) -> dict[int, str]:
    """묶음 하나 — 답 파일이 있고 같은 쪽(PDF 쪽 번호까지)이면 다시 보내지 않는다."""
    man, ans, at = work / f"{name}.json", work / f"{name}.md", at or {}
    key = nos if all(at.get(n, n) == n for n in nos) else [[n, at.get(n, n)] for n in nos]
    if not (ans.exists() and man.exists() and json.loads(man.read_text(encoding="utf-8")) == key):
        imgs = _save_images(src, nos, work, name, at)
        text = prompt(imgs, nos, hints)
        if len(nos) > 1 and (len(text) > MAX_PROMPT or len(text.encode()) > MAX_BYTES):   # 반으로 나눠 보낸다
            h = len(nos) // 2
            return {**_send(work, f"{name}a", src, nos[:h], hints, ask, model, at),
                    **_send(work, f"{name}b", src, nos[h:], hints, ask, model, at)}
        q = work / f"{name}_질문.md"
        q.write_text(text, encoding="utf-8")
        man.write_text(json.dumps(key), encoding="utf-8")
        ans.unlink(missing_ok=True)     # 옛 묶음의 답 — 새 쪽 목록과 짝지어 읽히지 않게
        gate()
        ans.write_text(ask(q, model), encoding="utf-8")
    return split_answer(ans.read_text(encoding="utf-8"), nos)


def _harvest(work: Path, send: list[int], hints: dict) -> dict[int, str]:
    """작업 폴더에 받아 둔 답에서 아직 못 쓴 쪽을 찾는다 — 묶음 크기가 바뀌었거나 쪽 표지를 못 알아봐 버렸던 답."""
    got = {}
    for ans in sorted(work.glob("*.md"), key=lambda p: p.stat().st_mtime):
        if not ans.name.endswith("_질문.md"):
            got.update({n: t for n, t in split_answer(ans.read_text(encoding="utf-8"), send).items()
                        if not fe.check(t, hints[n])})
    return got


def run_book(md: Path, size: int = SIZE, model: str = "auto", ask=None, work_root: Path | None = None,
             backup_dir: Path | None = None, dry_run: bool = False, out_dir: Path | None = None,
             pdf: Path | None = None, progress=None) -> dict:
    """한 권 → {책, 보낼, 묶음, 합격, 불합격{쪽: 사유}, 상태}. ask 오류는 위로 던진다(호출부가 다시 시도한다).
    out_dir: 원래 파일을 두고 이 폴더에 쓴다. pdf: 원본을 아는 호출자(① 처리 직후). progress(받은 쪽, 보낼 쪽)."""
    ask = ask or ask_agy
    row = {"책": md.name, "보낼": 0, "묶음": 0, "합격": 0, "불합격": {}, "상태": ""}
    pages, meta, skip = fe._load(md)
    if skip:
        row["상태"] = f"건너뜀 — {skip}"
        return row
    by = {p.page_num: p for p in pages}
    hints = {n: fe.hints_of(p) for n, p in by.items()}
    if not dry_run and layout_detect.available() and (found := pdf or fe.find_pdf(md, meta)):
        at = page_map(found, int(meta.get("total_pages") or 0))
        if at:          # 표·도식이 실제로 있는 쪽만 보내려고 먼저 이 PC 에서 본다(무료, 쪽당 1~3초·한 번만)
            layout_detect.scan(md, found, {n: at[n] for n, p in by.items() if n in at and not p.is_blank}, gate)
    _, send = fe.pages_to_send(md, pages)
    cache = fe._read_cache(md)
    work = (work_root or WORK) / md.stem
    first, second = (LOW, HIGH) if model == "auto" else (model, model)
    if send and not dry_run and (kept := _harvest(work, send, hints)):
        cache.update({str(n): {"md": t} for n, t in kept.items()})
        fe._write_cache(md, cache)
        send = [n for n in send if n not in kept]
        row["살림"] = len(kept)

    def diagrams() -> list[int]:
        """싼 모델로 받은 도식 쪽 — 정밀 모델로 한 번 더 받을 쪽(멈췄다 이어 해도 보관분의 표시로 안다)."""
        return sorted(int(n) for n, v in cache.items() if model == "auto" and v.get("model") == LOW
                      and "[도식]" in v.get("md", "") and int(n) in by)

    again = diagrams()
    row["보낼"], row["묶음"] = len(send), len(bundles(send, size))
    src = (pdf or fe.find_pdf(md, meta)) if send or again else None
    if (send or again) and src is None:
        row["상태"] = "건너뜀 — 원본 PDF 를 찾지 못함"
        return row
    if dry_run:
        row["상태"] = "시험(보내지 않음)"
        return row
    if send or again:
        at = page_map(src, int(meta.get("total_pages") or 0))
        why = ("원본 PDF 쪽수가 OCR 때와 다르고 지운 쪽 기록이 없음" if at is None
               else "원본 PDF 에 없는 쪽(간지·중복으로 지운 쪽)")
        at = at or {}
        for n in [n for n in send if n not in at]:    # 보내지 않는다 — 받아 둔 쪽은 아래에서 그대로 끼운다
            row["불합격"][n] = why
        send, again = [n for n in send if n in at], [n for n in again if n in at]
        work.mkdir(parents=True, exist_ok=True)
    seen = set()

    def take(name: str, nos: list[int], use: str) -> list[int]:
        got, bad = _send(work, name, src, nos, hints, ask, use, at), []
        for n in nos:
            why = fe.check(got[n], hints[n]) if n in got else "답에 이 쪽이 없음"
            if not why:
                cache[str(n)] = {"md": got[n], "model": use}
                row["불합격"].pop(n, None)
            elif str(n) in cache:                    # 도식을 다시 받다 떨어진 쪽 — 먼저 받은 글을 쓴다
                cache[str(n)]["model"] = use
            else:
                row["불합격"][n] = why
                bad.append(n)
        fe._write_cache(md, cache)                   # 묶음마다 — 도중에 멈춰도 받은 쪽은 남는다
        seen.update(nos)
        if progress:
            progress(len(seen), row["보낼"])
        return bad

    stopped = False
    try:
        bad = []
        for i, nos in enumerate(bundles(send, size), 1):
            bad += take(f"{i:02d}", nos, first)
        for i, nos in enumerate(bundles(diagrams() if send else again, size), 1):
            take(f"도_{i:02d}", nos, second)
        for n in bad:                                 # 불합격 쪽은 한 쪽씩 한 번 더
            take(f"재_{n}", [n], second)
    except Stopped:
        stopped = True
    row["합격"] = sum(str(n) in cache for n in send)
    rep = fe.resplice(md, backup_dir, out_dir)
    row["상태"] = ((f"끼움 {len(rep['done'])}쪽" if rep["done"] or send else "보낼 쪽 없음")
                 + (f" · 못 끼움 {len(rep['skipped'])}쪽" if rep["skipped"] else "")
                 + (f" · 전에 받아 둔 답에서 {row['살림']}쪽 살림" if row.get("살림") else ""))
    if stopped:
        row["상태"] = "중지 — 다시 실행하면 이어서 한다 · " + row["상태"]
        row["중지"] = True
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


def set_cache(mds) -> None:
    """02_결과 밖의 책이면 보관분을 이 프로그램 쪽에 둔다(남의 폴더에 보관 폴더를 만들지 않는다)."""
    if any(Path(m).parent.resolve() != RESULTS.resolve() for m in mds):
        fe.CACHE_DIR = RESULTS / "_재처리" / "_표도식"


def launch(paths: list[str], model: str = "auto", out: str = "") -> str:
    if (s := running()):
        return f"이미 실행 중입니다(PID {s['pid']}) — 끝난 뒤 다시 누르세요."
    paths = [p for p in paths if p and Path(p).exists()]
    if not paths:
        return "폴더를 찾을 수 없습니다."
    if (why := ready()):
        return why
    log = ROOT / "_백업" / f"표보강_AG_실행로그_{time.strftime('%Y%m%d_%H%M%S')}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    CONTROL.unlink(missing_ok=True)
    job = {"log": str(log), "total": _count_books(paths), "paths": paths, "model": model, "out": out}
    STATE.write_text(json.dumps({"pid": 0, **job}, ensure_ascii=False), encoding="utf-8")
    # DETACHED_PROCESS 를 함께 주면 CREATE_NO_WINDOW 가 무시돼 콘솔이 없는 프로그램이 되고, 그 안에서 부르는
    # language_server.exe·pdftoppm.exe 가 저마다 새 콘솔 창을 띄운다(2026-12-19 신고)
    with open(log, "w", encoding="utf-8") as f:
        p = subprocess.Popen([sys.executable, "-X", "utf8", "-u", str(Path(__file__)), "--job", str(STATE)],
                             cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    STATE.write_text(json.dumps({"pid": p.pid, **job}, ensure_ascii=False), encoding="utf-8")
    return f"시작했습니다(PID {p.pid}) — 화면을 닫아도 계속 돕니다."


def pause() -> str:
    if not (s := running()):
        return "실행 중인 보강이 없습니다."
    if "model" not in s:
        return "고치기 전 프로그램으로 시작한 보강이라 멈출 수 없습니다 — 끝나기를 기다리세요."
    CONTROL.write_text("pause", encoding="utf-8")
    return "지금 보낸 묶음을 받으면 멈춥니다."


def stop() -> str:
    msg = pause()
    if CONTROL.exists() and running():
        CONTROL.write_text("stop", encoding="utf-8")
        return "중지합니다 — 받은 쪽까지 책에 넣고 끝냅니다."
    return msg


def resume() -> str:
    """일시 멈춤이면 풀고, 중지했거나 꺼진 뒤면 같은 책·모델·폴더로 다시 시작한다(받은 쪽은 건너뛴다)."""
    s = _state()
    if not s:
        return "이어서 할 보강이 없습니다."
    if running():
        if _control() == "stop":
            return "중지하는 중입니다 — 끝난 뒤 다시 누르세요."
        CONTROL.unlink(missing_ok=True)
        return "이어서 합니다."
    return launch(s["paths"], s.get("model", "auto"), s.get("out", ""))


def progress_of(log: Path, total: int) -> dict:
    p = {"끝난 책": 0, "전체 책": total, "보낸 책": 0, "보낸 쪽": 0, "합격": 0, "불합격": 0, "오류": 0, "마지막": "", "중지": False}
    try:
        lines = Path(log).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return p
    for l in lines:
        if (m := _ROW_RE.search(l)):
            p["끝난 책"] += 1
            sent = 0 if "건너뜀" in l else int(m.group(1))     # 원본 PDF 가 없어 건너뛴 책은 보내지 않았다
            p["보낸 책"] += sent > 0
            p["보낸 쪽"] += sent
            p["합격"] += int(m.group(2))
            p["불합격"] += int(m.group(3))
        elif "— 오류(" in l:
            p["오류"] += 1
    p["중지"] = any(l == "[중지]" for l in lines)
    p["마지막"] = next((l for l in reversed(lines) if l.strip()), "")
    return p


def phase(s: dict | None = None, p: dict | None = None) -> str:
    """none · run · pausing · paused · stopping · stopped · done — 화면의 상태 글과 버튼이 같은 값을 쓴다."""
    s = s or _state()
    if not s:
        return "none"
    p = p or progress_of(Path(s["log"]), s.get("total", 0))
    if _alive(s["pid"]):
        return {"pause": "paused" if p["마지막"] == "[일시 멈춤]" else "pausing", "stop": "stopping"}.get(_control(), "run")
    return "done" if p["마지막"].startswith("합계 — ") and not p["중지"] else "stopped"


def status_text() -> str:
    """대시보드 진행 표(마지막 실행 기준)."""
    import html as _h
    s = _state()
    if not s:
        return "Antigravity 보강을 아직 실행하지 않았습니다."
    p = progress_of(Path(s["log"]), s.get("total", 0))
    state = {"run": f"실행 중(PID {s['pid']})", "pausing": "멈추는 중 — 보낸 묶음을 받고 있습니다", "paused": "일시 멈춤",
             "stopping": "중지하는 중 — 받은 쪽까지 책에 넣고 있습니다", "done": "끝남",
             "stopped": "중지됨 — 「이어서 하기」를 누르면 남은 쪽부터 합니다"}[phase(s, p)]
    rows = "".join(f"<tr><td>{k}</td><td>{p[k]:,}</td></tr>" for k in ("끝난 책", "전체 책", "보낸 책", "보낸 쪽",
                                                                        "합격", "불합격", "오류"))
    where = " · ".join(s["paths"][:2]) + (f" 외 {len(s['paths']) - 2}개" if len(s["paths"]) > 2 else "")
    info = f"대상: {where}" + (f" · 저장: {s['out']}" if s.get("out") else "") + f" · 모델: {MODELS.get(s.get('model'), '-')}"
    return (f"<b>{state}</b><div style='font-size:12px;overflow-wrap:anywhere'>{_h.escape(info)}</div><table>{rows}</table>"
            f"<div style='font-size:12px;opacity:.75;overflow-wrap:anywhere'>최근: {_h.escape(p['마지막'][:160])}<br>로그: {_h.escape(s['log'])}</div>")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--job", help="대시보드가 적은 작업 파일(paths·model·out)")
    ap.add_argument("--out", default="", help="결과를 쓸 폴더 — 비우면 원래 파일에 바로 넣는다")
    ap.add_argument("--size", type=int, default=SIZE, help="묶음 하나의 쪽 수")
    ap.add_argument("--model", default="auto", help="auto|gemini-3.8-flash-low|flash|pro|모델 ID")
    ap.add_argument("--retries", type=int, default=3, help="책 하나의 시도 횟수")
    ap.add_argument("--rest", type=int, default=5, help="오류 뒤 쉬는 분")
    ap.add_argument("--books", type=int, default=0, help="앞에서부터 이만큼만(0 = 전부)")
    ap.add_argument("--dry-run", action="store_true", help="묶음만 세고 보내지 않는다")
    ap.add_argument("--wait", type=int, default=WAIT_MIN, help="묶음 하나의 답을 기다리는 분")
    ap.add_argument("--conv-pages", type=int, default=CONV_PAGES, help="대화창 하나에 이어 보낼 쪽 수")
    a = ap.parse_args(argv)
    if a.job:
        job = json.loads(Path(a.job).read_text(encoding="utf-8"))
        a.paths, a.model, a.out = job["paths"], job["model"], job["out"]
        globals()["_WORKER"] = True
    globals()["WAIT_MIN"] = a.wait
    globals()["CONV_PAGES"] = a.conv_pages
    mds = []
    for p in map(Path, a.paths):
        mds += sorted(p.glob("*.md")) if p.is_dir() else [p]
    set_cache(mds)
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
                gate()
                row = run_book(md, a.size, a.model, backup_dir=backup, dry_run=a.dry_run,
                               out_dir=Path(a.out) if a.out else None)
                break
            except Stopped:
                break
            except Exception as e:  # noqa: BLE001 — Antigravity 오류·시간 초과·한도: 받은 묶음은 남아 다음 시도가 이어 한다
                print(f"{md.name[:50]} — 오류({attempt}/{a.retries}): {type(e).__name__}: {str(e).strip()[:200]}", flush=True)
                end = time.time() + (a.rest * 60 if attempt < a.retries else 0)
                while time.time() < end and not _stop_asked():
                    time.sleep(2)
        if row is None and _stop_asked():
            break
        if row is None:
            row = {"책": md.name, "보낼": 0, "묶음": 0, "합격": 0, "불합격": {}, "상태": "실패 — 다시 실행하면 이어서 한다"}
        done += bool(row["보낼"]) and not row["상태"].startswith("건너뜀")
        row["초"] = round(time.time() - t0)
        rows.append(row)
        print(f"{md.name[:50]} — 보낼 {row['보낼']}쪽 · 묶음 {row['묶음']} · 합격 {row['합격']} · "
              f"불합격 {len(row['불합격'])} · {row['상태']} · {row['초']}초", flush=True)
        if row.get("중지"):
            break
    if _stop_asked():
        print("[중지]", flush=True)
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
    return 2 if bad or any(r["상태"].startswith("실패") for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
