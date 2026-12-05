"""사용자 오타 사전 — ② 탭 의심 목록에서 사람이 확인해 등록한 '틀린 말 → 고칠 말'만 적용한다.

korean_corrector.TYPO_DICT 는 MyOCR·파일형식변환기_MD 와 같은 파일로 동기화돼 있어 손대지 않고,
01_OCR 에서만 쓰는 사전을 따로 둔다(intent 2026-10-17-로컬-맞춤법-자동교정).
글자 교정 오교정 0건이 기준이라 사람이 등록한 항목 말고는 글자를 바꾸지 않는다.

안전장치(등록 시 거부):
  - 틀린 말이 2자 미만 — '이→의' 같은 것은 다른 낱말 속에서 바뀐다.
  - 고칠 말이 틀린 말을 품음 — 돌릴 때마다 다시 바뀐다(두 번 적용해도 같아야 한다).
  - 기존 항목과 연쇄 — 한 항목의 고칠 말 속에 다른 항목의 틀린 말이 들어 있으면 결과가 순서에 좌우된다.
"""
from __future__ import annotations

import re
from pathlib import Path

from core import spacing

PATH = Path(__file__).resolve().parent.parent / "user_typos.tsv"
REMOVED_PATH = PATH.with_name("user_typos_removed.tsv")   # 정리에서 뺀 쌍 — 백업 합치기·재등록으로 되살아나지 않게
_HEADER = "# 사용자 오타 사전 — 틀린 말<TAB>고칠 말. ② 일괄 처리 탭 '의심 목록'에서 등록한다.\n"
_MIN_LEN = 2

_cache: dict[Path, tuple[float, dict[str, str], re.Pattern | None]] = {}


def load(path: Path | None = None) -> dict[str, str]:
    return dict(_compiled(path or PATH)[1])


def _compiled(path: Path) -> tuple[float, dict[str, str], re.Pattern | None]:
    mtime = path.stat().st_mtime if path.exists() else -1.0
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit
    pairs: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            wrong, _, right = line.partition("\t")
            if wrong and right:
                pairs[wrong] = right
    # 긴 것부터 — '지해를' 이 '지해' 보다 먼저 맞는다. 한 번에 치환해 연쇄가 없다.
    pat = re.compile("|".join(map(re.escape, sorted(pairs, key=len, reverse=True)))) if pairs else None
    _cache[path] = (mtime, pairs, pat)
    return _cache[path]


_HANGUL_RE = re.compile(r"[가-힣]")
_GUARD_MARGIN = 3.0   # spacing._JOIN_MARGIN 과 같은 값


def _window(text: str, start: int, end: int) -> tuple[int, int]:
    """[start, end) 를 품은 어절과 같은 줄의 앞뒤 어절 하나씩 — 문맥 점수를 잴 범위."""
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    le = len(text) if le == -1 else le
    toks = [(ls + t.start(), ls + t.end()) for t in re.finditer(r"\S+", text[ls:le])]
    i = next(k for k, (s, e) in enumerate(toks) if e > start)
    j = next((k for k, (s, e) in enumerate(toks) if e >= end), len(toks) - 1)
    return toks[max(i - 1, 0)][0], toks[min(j + 1, len(toks) - 1)][1]


def improves(text: str, start: int, end: int, right: str) -> bool:
    """text[start:end] 를 right 로 바꾸면 그 자리 문맥(앞뒤 어절)의 Kiwi 점수가 _GUARD_MARGIN 이상 오르는가.
    kiwipiepy 가 없거나 한글이 없는 바꿈은 판단하지 않고 True."""
    if not spacing.is_available() or not _HANGUL_RE.search(text[start:end] + right):
        return True
    a, b = _window(text, start, end)
    before = text[a:b]
    after = before[:start - a] + right + before[end - a:]
    with spacing._lock:
        k = spacing._get()
        return k.analyze(after)[0][1] - k.analyze(before)[0][1] >= _GUARD_MARGIN


def apply(text: str, path: Path | None = None) -> tuple[str, int]:
    """(본문, 바꾼 곳 수).

    바꿀 자리마다 improves() 로 문맥이 확실히 나아질 때만 바꾼다. 틀린 말이 정상 낱말 속에 들어 있으면
    부분 일치로 낱말을 망가뜨린다 — 2026-12-05 실측: 하루 새 등록된 973개 중 '지를→쥐를'('에너지를'→'에너쥐를')·
    '이디→어디'('아이디어')·'전히→전이'('여전히') 등이 책마다 수백 곳을 망쳤다(11권).
    """
    _, pairs, pat = _compiled(path or PATH)
    if not text or pat is None:
        return text, 0
    out, last, n = [], 0, 0
    for m in pat.finditer(text):
        right = pairs[m.group()]
        if not improves(text, m.start(), m.end(), right):
            continue
        out.append(text[last:m.start()])
        out.append(right)
        last = m.end()
        n += 1
    out.append(text[last:])
    return "".join(out), n


def count(text: str, wrong: str) -> int:
    """등록 전 '본문에서 몇 곳 바뀌는지' 보여 주기용."""
    return text.count(wrong) if wrong else 0


def _reject_reason(wrong: str, right: str, pairs: dict[str, str]) -> str:
    if len(wrong) < _MIN_LEN:
        return f"틀린 말은 {_MIN_LEN}자 이상이어야 합니다"
    if not right or wrong == right:
        return "고칠 말이 비었거나 틀린 말과 같습니다"
    if wrong in right:
        return "고칠 말 안에 틀린 말이 들어 있어 돌릴 때마다 다시 바뀝니다"
    if any(wrong in r for r in pairs.values()) or any(w in right for w in pairs):
        return "이미 등록한 항목과 겹쳐 결과가 순서에 따라 달라집니다"
    return ""


_MIN_FIT = 1 / 3   # 책 안에서 고쳐지는 자리가 이 비율 아래면 틀린 말이 정상 낱말 조각이다


def _context_reason(wrong: str, right: str, text: str) -> str:
    """등록하려는 책 본문에서 improves() 를 통과하는 자리가 드물면 거부한다.
    2026-12-05: '지를→쥐를'(1,586곳 중 2곳)·'이에→위에'(1,054곳 중 20곳)·'전히→전이'(1,336곳 중 32곳)가
    의심 목록에서 등록돼 결과 13권을 망쳤다 — 틀린 말이 정상 낱말('에너지를'·'사이에'·'여전히') 속에 흔했다."""
    spots = [m.start() for m in re.finditer(re.escape(wrong), text)]
    if not spots:
        return ""
    fit = sum(improves(text, s, s + len(wrong), right) for s in spots)
    if fit < max(1, len(spots) * _MIN_FIT):
        return f"이 책 {len(spots)}곳 중 {fit}곳만 고쳐져 정상 낱말을 망가뜨립니다"
    return ""


def add(new_pairs, path: Path | None = None, text: str | None = None) -> tuple[int, list[tuple[str, str, str]]]:
    """(등록 수, [(틀린 말, 고칠 말, 거부 사유)]). 같은 틀린 말은 새 고칠 말로 바꾼다.
    text(등록하는 책 본문)를 주면 그 본문에서 문맥 검사(_context_reason)도 한다."""
    path = path or PATH
    pairs = load(path)
    removed = load(REMOVED_PATH) if path == PATH else {}
    added, rejected = 0, []
    for wrong, right in new_pairs:
        wrong, right = (wrong or "").strip(), (right or "").strip()
        others = {w: r for w, r in pairs.items() if w != wrong}
        reason = (("2026-12-05 사전 정리에서 잘못된 항목으로 뺀 것입니다" if removed.get(wrong) == right else "")
                  or _reject_reason(wrong, right, others) or (_context_reason(wrong, right, text) if text else ""))
        if reason:
            rejected.append((wrong, right, reason))
            continue
        pairs[wrong] = right
        added += 1
    if added:
        path.write_text(_HEADER + "".join(f"{w}\t{r}\n" for w, r in pairs.items()), encoding="utf-8")
        _cache.pop(path, None)   # 같은 초 안에 다시 쓰면 수정시각이 같아 옛 사전을 쓴다
    return added, rejected
