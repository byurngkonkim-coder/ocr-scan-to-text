"""MD 일괄 개선 도구 — AI 교정: 판독이 엇갈린 낱말만 켜져 있는 Antigravity 앱(구독 로그인, API 키 없음)에 묻는다.

뒤죽박죽 경영상식 한 권으로 견준 결과(2026-12-27): 책 글을 모두 보내면 질문 25번·25만 자에 약 300곳, 엇갈린 낱말만 보내면
질문 2번·3만 5천 자에 298곳을 바로잡았다. 그래서 낱말만, 여러 책을 섞어 한 질문을 채워 보낸다.
AI 는 번호만 고른다 — 글자는 PDF 판독이 읽은 것이라 AI 가 지어낸 글이 들어가지 않는다.
낱말 앞뒤 서른 자쯤이 Antigravity(구글)로 나간다. 사용자가 'AI 교정' 을 눌렀을 때만 쓴다.
"""
from __future__ import annotations

import json
import re
import subprocess
import time

ASK_SIZE = 400          # 한 질문에 담는 낱말. 250개씩 물을 때 고른 164개 가운데 162개를 똑같이 골랐다
AT_ONCE = 3             # 동시에 묻는 수
WAIT_MIN = 10
TITLE = "MD 교정"

_PROMPT = """스캔한 한국어 책을 두 프로그램이 읽었다. 읽은 글자가 다른 자리를 { 가 | 나 } 로 적었다. 앞뒤 글을 보고 책에 인쇄된 글자가 "나" 인 것이 분명한 번호만 고른다.

- "가" 가 맞거나, 둘 다 말이 되거나, 둘 다 틀렸거나, 모르겠으면 고르지 않는다.
- 맞춤법·표기를 더 좋게 다듬는 것이 아니다. 외국 이름·상표·전문 용어·사람 이름은 "가" 도 책이 고른 표기일 법하면 그대로 둔다.
- 앞뒤 글에도 잘못 읽힌 글자가 있을 수 있다.
- 여러 책에서 모은 것이라 번호끼리 이어지지 않는다. 처음부터 끝까지 빠짐없이 본다.

번호만 담은 JSON 배열 하나를 출력한다. 설명·코드블록 없음. 예: [3, 17, 42]

"""


def prompt(items: list[dict]) -> str:
    return _PROMPT + "\n".join(f"{i}. …{c['l']}{{ {c['old']} | {c['new']} }}{c['r']}…" for i, c in enumerate(items, 1))


def numbers(reply: str, count: int) -> set[int]:
    """답 → 고른 자리(0부터). 묻지 않은 번호가 있거나 거의 다 골랐으면 믿지 않는다."""
    found = re.findall(r'\[[\d,\s]*\]', reply)
    if not found:
        raise RuntimeError("AI 답에 번호가 없음")
    try:
        got = {n - 1 for n in json.loads(found[-1])}
    except ValueError:
        raise RuntimeError("AI 답을 읽을 수 없음") from None
    if got - set(range(count)) or count >= 50 and len(got) > count * .8:
        raise RuntimeError("AI 답의 번호가 이상함")
    return got


def ready() -> str:
    """앱에 보낼 수 있으면 '', 아니면 까닭."""
    import agy_enrich
    return agy_enrich.ready()


def _talk(text: str) -> str:
    """새 대화로 묻고 답을 받는다. 끝난 대화는 앱의 '보관' 으로 옮겨 대화 목록에 쌓이지 않게 한다."""
    import agy_enrich as ae
    agy = ae._agy()
    try:
        out = json.loads(agy.agentapi("new-conversation", "--model=flash", f"--title={TITLE}", "--", agy.ADVISOR_NOTE + text))
        conv = out["response"]["newConversation"]["conversationId"]
    except (SystemExit, ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(str(e)) from None
    try:
        end = time.time() + WAIT_MIN * 60
        while time.time() < end:
            time.sleep(3)
            s, _ = agy.steps(conv)
            if s and any(t.get("name") == "run_command" for t in s[-1].get("tool_calls") or []):
                raise RuntimeError("Antigravity 가 답 대신 명령을 부름")
            if reply := agy.reply_if_done(conv, 0, False, time.time()):
                return reply
        raise RuntimeError(f"{WAIT_MIN}분 안에 답이 없음")
    finally:
        ae._archive(agy, conv)


def ask(items: list[dict]) -> set[int]:
    """'나' 가 맞다고 고른 자리들. 답이 이상하면 한 번만 더 묻는다."""
    try:
        return numbers(_talk(prompt(items)), len(items))
    except RuntimeError:
        return numbers(_talk(prompt(items)), len(items))
