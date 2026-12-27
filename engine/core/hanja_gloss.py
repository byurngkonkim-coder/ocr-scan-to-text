"""한자 병기 R-23 — 2026-12-26. 바로 옆의 한글 독음을 증거로 한자를 살리고 표기를 고르게 한다.

독음표(core/hanja_readings.tsv, 소리<탭>한자들)는 보관 자료의 '한글(漢字)' 짝에서 뽑은 기준 글자와
KS X 1001 한자가 소리 순서로 놓인 점으로 만들었다. 소리가 확실하지 않은 글자는 앞뒤 두 소리에 모두 올라 있다 —
글자를 '확인'하는 데만 쓰고, 한자에서 독음을 지어내는 데는 쓰지 않는다.
"""
from __future__ import annotations

import ctypes
import re
import sys
from functools import lru_cache
from pathlib import Path

_TABLE = Path(__file__).with_name("hanja_readings.tsv")
HJ = "一-鿿㐀-䶿"
_LEADS = {"ㄹ": ("ㄴ", "ㅇ"), "ㄴ": ("ㅇ",)}                        # 두음법칙: 력→역, 녀→여, 로→노
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"


@lru_cache(maxsize=1)
def _sounds() -> dict[str, frozenset[str]]:
    out: dict[str, set[str]] = {}
    for line in _TABLE.read_text(encoding="utf-8").splitlines():
        sound, _, chars = line.partition("\t")
        n = ord(sound) - 0xAC00
        cho = _CHO[n // 588]
        alts = {sound} | {chr(0xAC00 + _CHO.index(c) * 588 + n % 588) for c in _LEADS.get(cho, ())}
        for ch in chars:
            out.setdefault(ch, set()).update(alts)
    return {c: frozenset(s) for c, s in out.items()}


@lru_cache(maxsize=4096)
def to_traditional(ch: str) -> str:
    """간체자 → 번체자(중국어 모델이 '鮑'를 '鲍'로 읽는다). 윈도우 글자 변환을 쓰고, 없으면 그대로."""
    if sys.platform != "win32" or ch in _sounds():       # 표에 있는 글자는 그대로('迹'을 '跡'으로 바꾸지 않는다)
        return ch
    buf = ctypes.create_unicode_buffer(4)
    n = ctypes.windll.kernel32.LCMapStringEx("zh-CN", 0x04000000, ch, len(ch), buf, 4, None, None, 0)
    return buf.value if n == len(ch) else ch


def reads(ch: str, sound: str) -> bool:
    return sound in _sounds().get(ch, ())


def agree(hangul: str, hanja: str) -> int:
    """자리마다 소리가 맞는 글자 수. 길이가 다르면 0."""
    return sum(reads(h, k) for k, h in zip(hangul, hanja)) if len(hangul) == len(hanja) else 0


def is_pair(hangul: str, hanja: str) -> bool:
    """독음 짝인가 — 두 글자까지는 모두, 그보다 길면 셋 가운데 둘 넘게 맞아야 한다."""
    n = agree(hangul, hanja)
    return n == len(hanja) > 0 if len(hanja) <= 2 else n * 3 >= len(hanja) * 2


# ── 정제: 표기 ────────────────────────────────────────────────────────────
_HALF_RE = re.compile(rf"([가-힣]+)( ?)(\(?)([{HJ}]+)(\)?)")
_BACK_RE = re.compile(rf"([{HJ}]{{2,}}) ?([가-힣]+)")
_APART_RE = re.compile(rf"(?<![가-힣])([가-힣](?: [가-힣]){{1,3}})(?=\(([{HJ}]{{2,4}})\))")      # '환 공(桓公)'
_EMPTY_RE = re.compile(r"(?<=[가-힣'’\"”])\s?\(?\(\s*\)(?=[^\S\n]?[가-힣,.·:'’\"”)]|\s|$)")


def tidy(text: str) -> tuple[str, int]:
    """'이오 夷吾)로' → '이오(夷吾)로', '무지몽매無知蒙昧하다' → '무지몽매(無知蒙昧)하다',
    '牛羊우양' → '牛羊(우양)', 한자를 못 읽어 빈 '제()나라' → '제나라'. 소리가 맞는 짝만 바꾼다."""
    n = 0

    def front(m: re.Match) -> str:
        nonlocal n
        word, sp, op, han, cl = m.groups()
        if (op and cl) or (op and not cl and m.end() < len(text) and text[m.end()] not in "\n .,") \
                or len(word) < len(han) or not is_pair(word[-len(han):], han):
            return m[0]
        if not op and not cl and (sp or len(han) < 2):     # '사람 人間' 처럼 떨어져 있으면 병기로 보지 않는다
            return m[0]
        n += 1
        return f"{word}({han})"

    def back(m: re.Match) -> str:
        nonlocal n
        han, word = m.groups()
        if m.start() and text[m.start() - 1] == "(" or len(word) < len(han) or not is_pair(word[:len(han)], han):
            return m[0]
        n += 1
        return f"{han}({word[:len(han)]}){word[len(han):]}"

    text = _APART_RE.sub(lambda m: w if is_pair(w := m[1].replace(" ", ""), m[2]) else m[0], text)
    text = _HALF_RE.sub(front, text)
    text = _BACK_RE.sub(back, text)
    text, k = _EMPTY_RE.subn("", text)
    return text, n + k


_STRAY_RE = re.compile(r"(?<=[가-힣])[一-鿿](?=([가-힣])[가-힣]*)")
_JOSA_HEAD = set("은는이가을를의에와과도로만인하한할함으라며고란")


def drop_stray(text: str, corpus: str | None = None) -> str:
    """낱말 한가운데 잘못 끼어든 한자 한 글자를 뺀다('기舍술' → '기술', 불안세대 119쪽).
    빼고 난 두 글자가 책에 두 번 넘게 나오는 낱말일 때만 — 조사가 이어지는 '공자가仁을' 은 그대로 둔다."""
    corpus = corpus or text

    def sub(m):
        pair = m.string[m.start() - 1] + m[1]
        return m[0] if m[1] in _JOSA_HEAD or corpus.count(pair) < 3 else ""
    return _STRAY_RE.sub(sub, text)
