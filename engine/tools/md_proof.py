"""MD 일괄 개선 도구 — 띄어쓰기·오독 교정: 윈도우 한국어 문자 인식으로 PDF 를 한 번 더 읽어 새 MD 와 견준다.

뒤죽박죽 경영상식(2026-12-27)에서 손으로 확인한 방식을 규칙으로 옮겼다. 유료 호출·외부 전송 없음.
- 글자가 든 PDF: 문자 인식을 믿지 않고 PDF 글자의 띄어쓰기를 그대로 따른다(layer=True). 문자 인식은 자간이 좁은 글의 빈칸을
  버릇처럼 빠뜨려, 글자가 든 책 6권에서 바른 빈칸 약 2,000곳을 붙였다(2026-12-27 다른 작업에서 발견).
- 띄어쓰기(스캔): 읽은 것이 같고(세 번 읽어 둔 책은 두 벌 이상) Kiwi 도 같은 판단일 때만 고친다. 판독에서 줄이 바뀐 자리는 띄어쓰기를 알 수 없어 Kiwi 점수 차가 클 때만.
- 문장부호: 빠진 것만 넣는다. 가운뎃점은 명사 사이에만(작은따옴표를 '·' 로 읽는다).
- 글자: 두 벌 이상이 같고 Kiwi 점수가 뚜렷이 나아질 때만. 숫자·영문이 섞였거나, 점수가 모자라거나, 책에 자주 나오는
  말이면 고치지 않는다. 그 가운데 문장이 나아지는 것과 지금 숫자인 것만 검토 목록에 낸다(나머지는 문자 인식의 잡음) — 세 벌이 똑같이 틀리기도 한다('퍼스트 무버'→'무비').
- 제목·표·그림·인용·쪽 표지 줄은 건드리지 않는다. 낱말 표기도 통일하지 않는다(원본이 '유니버셜'이면 그대로).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

WIDTHS = (1909, 2400, 2900)     # 같은 쪽을 크기를 달리해 읽으면 틀리는 곳이 달라진다
READ_AT = (2400,)               # 새로 읽는 폭 — 한 번이면 된다. 처음 판독이 이미 한 벌이라 세 번 읽은 것과 띄어쓰기·부호가 99% 같았다(2026-12-27). 전에 세 번 읽어 둔 책은 셋 다 쓴다
BATCH = 12                      # 한 번에 그림으로 만드는 쪽 — 멈춤은 묶음 사이에서 듣는다
OCR_AT_ONCE = 4                 # 문자 인식을 나눠 돌리는 수(그림 한 장에 CPU 하나로 약 2초)
LETTER_MIN = 5.0                # 글자를 바꿀 Kiwi 점수 차(1.5 로는 뒤죽박죽에서 264곳 중 30곳 넘게 틀렸다)
STROKE_MIN = 20.0               # 획이 빠지는 쪽으로 바꿀 때의 점수 차 — 아래 _STROKES
BREAK_MIN = 2.0                 # 판독의 줄 끝에서 띄어쓰기를 바꿀 Kiwi 점수 차
COMMON_MIN = 12.0               # 책에 되풀이되는 말을 바꿀 점수 차(세 벌이 모두 같아야 한다) — '저럼한'은 20 넘고, 책의 표기인 '엘론'은 10.4
ASK_MIN = -2.0                  # 이보다 문장이 나빠지는 판독은 AI 에게도 묻지 않는다 — 분량이 절반으로 줄고, 고를 175곳 가운데 11곳을 놓친다
AROUND_L, AROUND_R = 18, 12     # AI 에게 보이는 앞뒤 글자 수
BIG_MIN = 8.0                   # 두 글자 이상 바꿀 때의 점수 차(세 벌이 모두 같아야 한다)
OCR_PS1 = Path(__file__).resolve().parent / "md_proof_ocr.ps1"
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"   # 5.1 에서만 된다

# 윈도우 문자 인식이 획을 빠뜨리는 버릇. 글자가 든 PDF 6권 240쪽(한글 25만 자)과 견주어 뽑았다(2026-12-27) — '칩'→'집', '야'→'아'
_STROKES = {tuple(x) for x in "ㅊㅈ ㅋㄱ ㅌㄷ ㄲㄱ ㄸㄷ ㅃㅂ ㅆㅅ ㅉㅈ ㅁㅇ ㅑㅏ ㅕㅓ ㅛㅗ ㅠㅜ ㅏㅣ ㅓㅣ ㅗㅡ ㅜㅡ ㅐㅔ ㅘㅚ ㅟㅝ".split()}
_JAMO = ("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ", "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")

_HAN = re.compile(r'[가-힣]')
_HANS = re.compile(r'[가-힣]+')
_MARK = re.compile(r'(?m)^(?=\[p\.\d+\]$)')
_KEEP_LINE = ("#", "[", "|", ">", "<", "(그림", "```")     # 이 줄은 손대지 않는다
_SAME = str.maketrans({"‘": "'", "’": "'", "`": "'", "´": "'", "“": '"', "”": '"', "，": ",", "．": ".", "。": ".", "？": "?", "！": "!",
                       "（": "(", "）": ")", "ㆍ": "·", "•": "·", "∙": "·", "・": "·"})


# ── 윈도우 문자 인식 ─────────────────────────────────────────────────────────

def _run_ps(*args: str, timeout: int) -> str:
    try:
        r = subprocess.run([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(OCR_PS1), *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


@lru_cache(maxsize=1)
def available() -> bool:
    """이 PC 에 윈도우 한국어 문자 인식과 Kiwi 가 있는가."""
    from core import spacing
    return spacing.is_available() and "ko-ready" in _run_ps("-Check", timeout=60)


def born_digital(pdf: Path) -> bool:
    """글자가 그림이 아니라 글자로 든 PDF 인가 — 스캔 그림 뒤에 숨은 OCR 글자(type 3)는 아니다."""
    import pymupdf
    with pymupdf.open(pdf) as doc:
        seen = [t["type"] for n in range(0, len(doc), max(1, len(doc) // 10)) for t in doc[n].get_texttrace()]
    return bool(seen) and seen.count(3) < len(seen) / 2


def _render(doc, n: int, width: int, path: Path) -> None:
    import pymupdf
    page = doc[n - 1]
    z = width / page.rect.width
    page.get_pixmap(matrix=pymupdf.Matrix(z, z), colorspace=pymupdf.csGRAY).save(path)
    if path.stat().st_size == 0:                       # 0바이트 그림이 남으면 문자 인식이 멈춘다
        path.unlink()


def _load(path: Path, key: list) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d["pages"] if d["pdf"] == key else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def read_pages(pdf: Path, saved: Path, stop: Path) -> dict[str, dict[str, list[str]]] | None:
    """{쪽: {폭: 줄들}}. 묶음마다 저장해 멈춰도 이어진다. 멈춤이면 None. 끝내 못 읽은 쪽은 빠져 있다."""
    import pymupdf
    key = [pdf.name, pdf.stat().st_size]
    pages = _load(saved, key)
    with pymupdf.open(pdf) as doc:
        for _ in range(2):                             # 문자 인식이 도중에 끊기면 빠진 쪽만 한 번 더
            todo = [(n, w) for n in range(1, len(doc) + 1) for w in READ_AT if str(w) not in pages.get(str(n), {})]
            for i in range(0, len(todo), BATCH * len(WIDTHS)):
                if stop.exists():
                    return None
                part = todo[i:i + BATCH * len(WIDTHS)]
                with tempfile.TemporaryDirectory(prefix="md_proof_", ignore_cleanup_errors=True) as tmp:
                    dirs = [Path(tmp) / str(k) for k in range(OCR_AT_ONCE)]
                    for d in dirs:
                        d.mkdir()
                    for k, (n, w) in enumerate(part):
                        _render(doc, n, w, dirs[k % OCR_AT_ONCE] / f"{n}_{w}.png")
                    with ThreadPoolExecutor(OCR_AT_ONCE) as ex:
                        list(ex.map(lambda d: _run_ps("-Dir", str(d), timeout=60 + 10 * len(part)), dirs))
                    for k, (n, w) in enumerate(part):
                        txt = dirs[k % OCR_AT_ONCE] / f"{n}_{w}.txt"
                        if txt.exists():
                            pages.setdefault(str(n), {})[str(w)] = txt.read_text(encoding="utf-8").splitlines()
                saved.parent.mkdir(parents=True, exist_ok=True)
                part_file = saved.with_suffix(".tmp")
                part_file.write_text(json.dumps({"pdf": key, "pages": pages}, ensure_ascii=False), encoding="utf-8")
                os.replace(part_file, saved)
            if not todo:
                break
    return pages


# ── 견주기 ───────────────────────────────────────────────────────────────────

class Reading:
    """판독 한 벌 — 공백을 뺀 글자들과, 글자마다 뒤가 붙었는지(J) 띄었는지(S) 줄이 바뀌었는지(W)."""

    def __init__(self, lines: list[str]):
        chars, gaps = [], []
        for line in lines:
            for c in line.strip():
                if c.isspace():
                    if gaps:
                        gaps[-1] = "S" if gaps[-1] != "W" else "W"
                else:
                    chars.append(c)
                    gaps.append("J")
            if gaps:
                gaps[-1] = "W"
        self.text, self.gaps = "".join(chars).translate(_SAME), gaps
        self._m = SequenceMatcher(None, "", self.text, autojunk=False)

    def ops(self, text: str) -> list[tuple[str, int, int, int, int]]:
        """문단이 있는 자리만 잘라 견준다 — '습니다' 같은 흔한 글자가 딴 데와 맞지 않게."""
        self._m.set_seq1(text)
        hit = self._m.find_longest_match(0, len(text), 0, len(self.text))
        if hit.size < min(8, max(3, len(text) * .6)):
            return []
        slack = 20 + len(text) // 10
        lo, hi = max(0, hit.b - hit.a - slack), min(len(self.text), hit.b - hit.a + len(text) + slack)
        return [(op, a, b, c + lo, d + lo) for op, a, b, c, d in
                SequenceMatcher(None, text, self.text[lo:hi], autojunk=False).get_opcodes()]


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi                         # 엔진의 Kiwi 와 섞어 쓰지 않는다(ocr_typos.py 의 접근 위반)
    return Kiwi(num_workers=1)


@lru_cache(maxsize=4096)
def _score(s: str) -> float:
    return _kiwi().analyze(s, top_n=1)[0][1]


def wants_space(left: str, right: str) -> bool:
    """붙여 쓴 left+right 를 Kiwi 가 그 사이에서 띄우는가."""
    seen, t = len(re.sub(r'\s', '', left)), _kiwi().space(left + right)
    for i, c in enumerate(t):
        seen -= not c.isspace()
        if not seen:
            return t[i + 1:i + 2].isspace()
    return False


def _drops_stroke(old: str, new: str) -> bool:
    """한 글자가 첫소리나 가운뎃소리 하나만 달라졌고, 그것이 문자 인식의 버릇인가."""
    if len(old) != 1 or len(new) != 1:
        return False
    split = lambda c: ((n := ord(c) - 0xAC00) // 588, n % 588 // 28, n % 28)
    diff = [(k, x, y) for k, (x, y) in enumerate(zip(split(old), split(new))) if x != y]
    return len(diff) == 1 and diff[0][0] < 2 and (_JAMO[diff[0][0]][diff[0][1]], _JAMO[diff[0][0]][diff[0][2]]) in _STROKES


class Para:
    """문단 하나를 세 벌과 견주어 고친다."""

    def __init__(self, line: str, book: str, letters: bool, layer: bool = False):
        self.chars, self.sp, self.layer = [], [], layer
        for c in line.strip():
            if c.isspace():
                self.sp[-1] = True
            else:
                self.chars.append(c)
                self.sp.append(False)
        self.key = "".join(self.chars).translate(_SAME)
        self.book, self.letters = book, letters
        self.done: list[dict] = []
        self.review: list[dict] = []
        self.spaces = 0

    def text(self, i: int = 0, j: int | None = None) -> str:
        j = len(self.chars) if j is None else j
        return "".join(self.chars[x] + (" " if self.sp[x] else "") for x in range(max(0, i), min(j, len(self.chars))))

    def fix(self, readings: list[Reading]) -> str:
        votes = [Counter() for _ in self.chars]
        edits: dict[tuple[int, int], list[tuple[str, str]]] = defaultdict(list)     # 자리 → [(글자, 앞뒤 띄어쓰기)]
        for r in readings:
            ops = r.ops(self.key)
            for k, (op, a, b, c, d) in enumerate(ops):
                if op == "equal":
                    if b - a >= 3:
                        for x in range(b - a - 1):
                            votes[a + x][r.gaps[c + x]] += 1
                    continue
                left = k and ops[k - 1][2] - ops[k - 1][1] >= 3
                right = k + 1 < len(ops) and ops[k + 1][2] - ops[k + 1][1] >= 3
                if left and right and b - a <= 4 and d - c <= 4:
                    edits[a, b].append((r.text[c:d], "".join(r.gaps[c - 1:d])))
                elif left and a == len(self.key) and r.text[c] in ".?!":            # 문단 끝에서 빠진 부호
                    edits[a, b].append((r.text[c], ""))
        self._spacing(votes)
        for (a, b), got in sorted(edits.items(), reverse=True):                     # 뒤에서부터 — 앞 자리 번호가 밀리지 않게
            (new, k), = Counter(t for t, _ in got).most_common(1)
            if k >= 2:
                self._edit(a, b, new, k, Counter(g for t, g in got if t == new).most_common(1)[0][0])
        return self.text().strip()

    def _spacing(self, votes: list[Counter]) -> None:
        for i, v in enumerate(votes[:-1]):
            x, y = self.chars[i], self.chars[i + 1]
            if v["S"] != v["J"] and max(v["S"], v["J"]) >= 2:
                want = v["S"] > v["J"]
                if want and x.isdigit() and not (y.isascii() and y.isalpha()):      # 문자 인식은 숫자 뒤를 버릇처럼 띄운다
                    continue
                if not want and (not x.isalnum() or x.isdigit() and y.isdigit()):   # 부호 뒤 공백·( ) 빈칸·나란한 두 수
                    continue
                if want and (x in "([·'\"" or y in ")]·,.?!'\""):                    # 부호 앞뒤를 새로 띄우지 않는다
                    continue
                if want != self.sp[i] and not self.layer and ((x + y).isascii() and (x + y).isalpha() or
                                                              wants_space(self.text(i - 14, i + 1).rstrip(), self.text(i + 1, i + 16)) != want):
                    continue
            elif v["W"] >= 2 and _HAN.match(x) and _HAN.match(y):
                l, r = self.text(i - 14, i + 1).rstrip(), self.text(i + 1, i + 16)
                gain = _score(f"{l} {r}") - _score(l + r)
                if abs(gain) <= BREAK_MIN:
                    continue
                want = gain > 0
            else:
                continue
            if want != self.sp[i]:
                self.sp[i] = want
                self.spaces += 1

    def _edit(self, a: int, b: int, new: str, votes: int, gaps: str) -> None:
        old = "".join(self.chars[a:b])
        if not old and new in tuple(".,?!·"):
            self._punct(a, new, votes, gaps)
        elif _HANS.fullmatch(old or new) and _HANS.fullmatch(new or old):
            self._letters(a, b, old, new, votes, gaps)
        elif re.search(r'[가-힣A-Za-z0-9]', old + new):
            gain = _score(self.text(a - 25, a) + new + self.text(b, b + 25)) - _score(self.text(a - 25, b + 25))
            if gain > 0 or re.search(r'\d', old):
                self._note(self.review, "숫자" if re.search(r'\d', old + new) else "영문·기호 섞임", a, b, new, votes, "사람이 PDF 를 보고 정할 것", round(gain, 1))

    def _punct(self, a: int, new: str, votes: int, gaps: str) -> None:
        if not _HAN.match(self.chars[a - 1]) or new == "·" and not (gaps[:1] == "J" and self._nouns(a)):
            return
        end = a == len(self.chars)
        if new in ".?!" and self.chars[a - 1] not in "다요까죠" or new == "," and self.chars[a - 1] in "다까" or \
                new == "·" and (end or not _HAN.match(self.chars[a])):
            return self._note(self.review, "부호", a, a, new, votes, "부호 종류가 확실하지 않음")
        self._note(self.done, "부호", a, a, new, votes, "")
        self.chars.insert(a, new)
        self.sp.insert(a, not end and new != "·" and self.chars[a + 1].isalnum())
        self.sp[a - 1] = False

    def _nouns(self, a: int) -> bool:
        """a 앞뒤가 모두 명사인가 — 문자 인식은 작은따옴표도 '·' 로 읽는다('시장·을', '이름은 ·독점')."""
        left = "".join(self.chars[max(0, a - 8):a])
        noun = ("NNG", "NNP", "SL", "XR", "XPN", "XSN")
        for t in _kiwi().tokenize(left + self.text(a, a + 8)):
            if t.end >= len(left) and t.start < len(left) and t.tag not in noun or t.start == len(left) and t.tag not in noun:
                return False
        return True

    def _letters(self, a: int, b: int, old: str, new: str, votes: int, gaps: str) -> None:
        gap = lambda g, now: now if g == "W" else g == "S"
        inner = [gap(g, False) for g in gaps[1:-1]] + [gap(gaps[-1], self.sp[b - 1])] if new else []
        before = gap(gaps[0], self.sp[a - 1]) if new else self.sp[a - 1] or self.sp[b - 1]
        l, r = self.text(a - 25, a).rstrip(), self.text(b, b + 25)
        now = self.text(a - 25, b + 25)
        then = l + (" " if before else "") + "".join(c + (" " if s else "") for c, s in zip(new, inner)) + r
        gain = _score(then) - _score(now)
        why = ""
        if not self.letters:
            why = "PDF 에 든 글자라 고치지 않음"
        elif len(new) < len(old):
            why = "글자가 줄어듦"
        elif len(new) > 1 and not (votes == 3 and gain > BIG_MIN):
            why = "여러 글자가 한꺼번에 다름"
        elif self._common(a, b, old, new) and not (votes == 3 and gain > COMMON_MIN):
            why = "책에 자주 나오는 말"
        elif gain <= LETTER_MIN:
            why = "더 자연스러운지 확실하지 않음"
        elif gain <= STROKE_MIN and _drops_stroke(old, new):
            why = "문자 인식이 자주 틀리는 글자"
        if why and gain <= 0:
            return
        self._note(self.review if why else self.done, "글자", a, b, new, votes, why, round(gain, 1))
        if not why:
            self.chars[a:b], self.sp[a:b] = list(new), inner
            self.sp[a - 1] = before

    def _common(self, a: int, b: int, old: str, new: str) -> bool:
        """지금 글자가 책에 되풀이되는가 — 바른 고유 낱말일 수도, 되풀이된 오독일 수도 있어 사람이 정한다."""
        p, n = self.key[max(0, a - 1):a], self.key[b:b + 1]
        for x, y in ((p + old, p + new), (old + n, new + n)):
            if len(x) > 1 and (k := self.book.count(x)) >= 4 and k >= 3 * self.book.count(y):
                return True
        return False

    def _note(self, to: list[dict], kind: str, a: int, b: int, new: str, votes: int, why: str, gain: float | str = "") -> None:
        i, j = a, b
        while i > 0 and not self.sp[i - 1]:
            i -= 1
        while j < len(self.chars) and not (j and self.sp[j - 1]):
            j += 1
        head, tail = "".join(self.chars[i:a]), "".join(self.chars[b:j])
        old = "".join(self.chars[a:b])
        to.append({"종류": kind, "지금": head + old + tail, "판독": head + new + tail, "빠질 글자": old, "넣을 글자": new, "같은 판독": votes,
                   "점수 차": gain, "까닭": why, "앞뒤 글": f"{self.text(a - 14, a)}[{old}→{new}]{self.text(b, b + 14)}".strip()})


# ── 책 한 권 ─────────────────────────────────────────────────────────────────

def _parts(md: str) -> tuple[list[str], list[int]]:
    """쪽 표지로 나눈 글과 그 쪽 번호(첫 표지 앞은 0)."""
    parts = _MARK.split(md)
    return parts, [int(re.match(r'\[p\.(\d+)\]', x)[1]) if x.startswith("[p.") else 0 for x in parts]


def _by_page(parts: list[str], nums: list[int], pages: dict):
    """(몇째 글, 쪽 번호, 그 쪽의 판독들) — 읽힌 쪽만."""
    lines = lambda n, w: pages.get(str(n), {}).get(str(w), [])
    for i, x in enumerate(parts):
        if not nums[i]:                                                             # 첫 쪽 표지 앞(문서 정보·차례 목록)
            continue
        n, end = nums[i], next((m for m in nums[i + 1:] if m), nums[i] + 1)
        span = range(n, max(n + 1, min(end, n + 6)))                                # 표지 없는 쪽의 글은 앞 표지 아래에 있다
        readings = [Reading([*lines(n - 1, w)[-6:], *(l for k in span for l in lines(k, w)), *lines(span[-1] + 1, w)[:6]]) for w in WIDTHS]
        readings = [r for r in readings if r.text]                                  # 문장이 쪽을 넘어가므로 앞뒤 쪽 몇 줄도 함께
        if readings:
            yield i, n, readings


def _skip(row: str) -> bool:
    return len(row.strip()) < 4 or row.lstrip().startswith(_KEEP_LINE)


def layer_pages(texts: dict[int, str]) -> dict[str, dict[str, list[str]]]:
    """PDF 에 든 글자 → read_pages 와 같은 모양. 빈칸 정보가 없는 쪽은 뺀다."""
    out = {}
    for n, t in texts.items():
        # '창 세 기' 처럼 벌려 쓴 글의 빈칸은 띄어쓰기가 아니다 — 줄이 바뀐 것처럼 모르는 자리로 둔다
        t = re.sub(r'(?<!\S)[가-힣](?:[ \xa0][가-힣]){2,}(?!\S)', lambda m: re.sub(r'\s', '\n', m[0]), t)
        letters = len(re.sub(r'\s', '', t))
        if letters and len(re.findall(r'\S[ \xa0]+\S', t)) >= letters * .05:
            out[str(n)] = {str(w): t.split("\n") for w in WIDTHS}
    return out


def proof(md: str, pages: dict[str, dict[str, list[str]]], letters: bool = True, layer: bool = False) -> tuple[str, dict]:
    """→ (고친 MD, {spaces, done, review, unread}). letters=False 면 글자는 고치지 않고 검토 목록에만 낸다. layer: pages 가 PDF 글자다."""
    parts, nums = _parts(md)
    book = re.sub(r'\s', '', md).translate(_SAME)
    out = {"spaces": 0, "done": [], "review": [], "unread": sorted(n for n in nums if n and not pages.get(str(n)))}
    for i, n, readings in _by_page(parts, nums, pages):
        rows, readings = parts[i].split("\n"), readings * 2 if len(readings) == 1 else readings       # 한 번만 읽은 책 — 처음 판독과 다르고 Kiwi 도 낫다고 할 때만 고친다
        code = False
        for j, row in enumerate(rows):
            if row.lstrip().startswith("```"):
                code = not code
            if code or _skip(row):
                continue
            p = Para(row, book, letters, layer)
            rows[j] = p.fix(readings)
            out["spaces"] += p.spaces
            out["done"] += [{"쪽": n, **d} for d in reversed(p.done)]
            out["review"] += [{"쪽": n, **d} for d in reversed(p.review)]
        parts[i] = "\n".join(rows)
    return "".join(parts), out


def suspects(md: str, pages: dict[str, dict[str, list[str]]]) -> list[dict]:
    """AI 에게 물을 낱말 — 판독이 다르게 읽은 한글(글자 수가 같은 것만). at 은 md 안의 글자 자리들.
    문장 속은 한 벌만 달라도, 표·그림에서 온 짧은 말은 두 벌이 같게 읽고 문장이 나아질 때만."""
    parts, nums = _parts(md)
    starts = [0]
    for x in parts:
        starts.append(starts[-1] + len(x))
    out = []
    for i, n, readings in _by_page(parts, nums, pages):
        base = starts[i]
        for row in parts[i].split("\n"):
            at, base = [base + k for k, c in enumerate(row) if not c.isspace()], base + len(row) + 1
            if _skip(row):
                continue
            p, votes = Para(row, "", True), Counter()
            for r in readings:
                seen = set()
                ops = r.ops(p.key)
                for k, (op, a, b, c, d) in enumerate(ops):
                    new = r.text[c:d]
                    if op == "replace" and b - a == d - c <= 4 and _HANS.fullmatch(p.key[a:b]) and _HANS.fullmatch(new) and \
                            0 < k < len(ops) - 1 and all(o[2] - o[1] >= 2 for o in (ops[k - 1], ops[k + 1])):
                        seen.add((a, b, new))
                votes.update(seen)
            found = {k: (v, ASK_MIN) for k, v in votes.items()}
            for (a, b, new), v in _short_words(p, readings).items():
                if v >= 2:
                    found.setdefault((a, b, new), (v, 0))
            for (a, b, new), (v, least) in sorted(found.items()):
                tail = (" " if p.sp[b - 1] else "")
                gain = _score(p.text(a - 25, a) + new + tail + p.text(b, b + 25)) - _score(p.text(a - 25, b + 25))
                if gain > least:
                    out.append({"쪽": n, "at": at[a:b], "old": p.key[a:b], "new": new, "votes": v, "gain": round(gain, 1),
                                "l": p.text(a - AROUND_L, a), "r": tail + p.text(b, b + AROUND_R),
                                "지금": _word(p, a, b, p.key[a:b]), "판독": _word(p, a, b, new)})
    return out


def _short_words(p: Para, readings: list[Reading]) -> Counter:
    """어느 판독에도 없는 세 글자 이상 낱말과, 한 글자만 다른 판독의 말. 그림 속 '스타벽스'는 앞뒤 글이 없어 문장으로는 못 견준다."""
    votes, i = Counter(), 0
    while i < len(p.key):
        j = i
        while j < len(p.key) and _HAN.match(p.key[j]) and (j == i or not p.sp[j - 1]):
            j += 1
        w = p.key[i:j]
        if len(w) >= 3 and not any(w in r.text for r in readings):
            for k in range(len(w)):
                rx = re.compile(re.escape(w[:k]) + "([가-힣])" + re.escape(w[k + 1:]))
                for r in readings:
                    votes.update((i + k, i + k + 1, y) for y in set(rx.findall(r.text)))
        i = max(j, i + 1)
    return votes


def _word(p: Para, a: int, b: int, mid: str) -> str:
    """a~b 를 mid 로 읽은 어절."""
    i, j = a, b
    while i > 0 and not p.sp[i - 1]:
        i -= 1
    while j < len(p.key) and not p.sp[j - 1]:
        j += 1
    return "".join(p.chars[i:a]) + mid + "".join(p.chars[b:j])


def swap_letters(md: str, picks: list[dict]) -> tuple[str, list[dict]]:
    """고른 낱말의 글자만 제자리에서 바꾼다. 같은 자리에 답이 둘이면 더 여러 벌이 읽은 것. → (새 MD, 고친 목록)"""
    chars, used, done = list(md), set(), []
    for s in sorted(picks, key=lambda s: (-s["votes"], -s["gain"])):
        if used & set(s["at"]):
            continue
        used |= set(s["at"])
        for k, c in zip(s["at"], s["new"]):
            chars[k] = c
        done.append({"쪽": s["쪽"], "종류": "글자", "지금": s["지금"], "판독": s["판독"], "빠질 글자": s["old"], "넣을 글자": s["new"],
                     "같은 판독": s["votes"], "점수 차": s["gain"], "까닭": "AI 가 고름", "앞뒤 글": f"{s['l']}[{s['old']}→{s['new']}]{s['r']}".strip()})
    return "".join(chars), sorted(done, key=lambda d: d["쪽"])


def damage(old: str, new: str, rep: dict) -> list[str]:
    """교정이 건드리면 안 되는 것을 건드렸는가 → 불합격 까닭."""
    why = []
    for name, rx in (("제목", r'(?m)^#+ .*$'), ("쪽 표지", r'(?m)^\[p\.\d+\]$'), ("표", r'(?m)^\|.*$'), ("인용·그림", r'(?m)^(?:>|<|\[그림|\(그림).*$'),
                     ("빈칸 ( )", r'[(（]\s*[)）]')):
        if re.findall(rx, old) != re.findall(rx, new):
            why.append(f"교정 뒤 {name} 달라짐")
    digits = lambda t: [re.findall(r'\d', x) for x in _MARK.split(t)]
    if digits(old) != digits(new):
        why.append("교정 뒤 숫자 달라짐")
    han = lambda t: len(_HAN.findall(t))
    wrote = sum(han(d["넣을 글자"]) - han(d["빠질 글자"]) for d in rep["done"])
    if han(new) - han(old) != wrote:
        why.append(f"교정 뒤 한글 수가 고친 목록과 맞지 않음({han(new) - han(old):+}자 / 목록 {wrote:+}자)")
    if abs(wrote) > han(old) * .01:
        why.append(f"교정 뒤 한글 수가 1% 넘게 달라짐({wrote:+}자)")
    return why


def grouped(rows: list[dict]) -> list[dict]:
    """같은 고침을 한 줄로 — 많이 나온 것부터. 사람이 한 번에 정할 수 있게."""
    by = defaultdict(list)
    for r in rows:
        by[r["종류"], r["지금"], r["판독"]].append(r)
    out = [{**g[0], "횟수": len(g), "쪽": " ".join(map(str, sorted({r["쪽"] for r in g})))} for g in by.values()]
    return sorted(out, key=lambda r: (r["종류"] != "숫자", -r["횟수"], int(r["쪽"].split()[0])))
