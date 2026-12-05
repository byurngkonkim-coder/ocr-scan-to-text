"""의심 목록 — Kiwi 오타 모드가 고치자고 하는 곳을 본문은 바꾸지 않고 목록으로만 낸다.

실측(2026-10-17, 『지혜의 기술』 문장 2,007개): 오타 모드가 바꾼 42곳 중 맞게 고친 것은 약 10곳
(지해→지혜·걷모습→겉모습), 나머지는 틀렸다(빛을→빚을·흘륨한→흙륨한). Kiwi 오타 모델은 타자
실수용이라 글자 모양이 비슷한 OCR 오류와 잘 맞지 않는다 → 자동 적용 금지, 사람이 확인해
user_typos 에 등록한 것만 다음부터 고친다(intent 2026-10-17-로컬-맞춤법-자동교정).

목록은 02_결과/_의심목록/{책이름}.tsv — 하위 폴더라 ② 탭의 '처리 완료' 판정(파일만 봄)을 흐리지 않는다.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from core import ocr_typos, spacing, user_typos

SUBDIR = "_의심목록"
_MODE = "basic_with_continual_and_lengthening"
_SURFACE_TAGS = ("N", "MAG", "MAJ", "MM", "XR")   # 형태 = 겉글자인 품사 — 용언·어미는 원형이라 바꿔 끼울 수 없다
_CTX = 15
_FIELDS = ("wrong", "suggestion", "count", "context")
_HEAD = "틀린 말\t제안\t횟수\t문맥"

# 띄어쓰기(spacing)와 Kiwi 를 따로 쓴다 — kiwipiepy 0.24 에서 한 인스턴스로 space() 뒤 tokenize(typos=)
# 를 부르면 확률적으로 프로세스가 접근 위반으로 죽는다(실측: 같은 인스턴스 5회 중 2~4회, 따로 쓰면 0회)
_lock = threading.Lock()
_kiwi = None


def _get():
    global _kiwi
    if _kiwi is None:
        from kiwipiepy import Kiwi
        _kiwi = Kiwi()
    return _kiwi


def _candidates(line: str, tokens) -> list[tuple[str, str]]:
    out = []
    for t in tokens:
        if not getattr(t, "typo_cost", 0):
            continue
        a, b = t.start, t.start + t.len
        span = line[a:b]
        # 조사·어미·용언(이→의·기울→귀울)과 글자 수가 달라지는 것(고칭→공)은 잡음이었다(1권 실측) —
        # OCR 오류는 글자 바뀜이라 같은 길이의 겉글자 품사만 남긴다
        if (t.form == span or len(t.form) != len(span) or not t.tag.startswith(_SURFACE_TAGS)
                or any(c.isspace() for c in t.form)):
            continue
        # 1자면 같은 어절 안에서 옆 글자를 붙인다 — 사전 등록은 2자 이상만 받는다
        while b - a < 2 and b < len(line) and not line[b].isspace():
            b += 1
        while b - a < 2 and a > 0 and not line[a - 1].isspace():
            a -= 1
        wrong = line[a:b]
        sugg = line[a:t.start] + t.form + line[t.start + t.len:b]
        if len(wrong) >= 2 and re.search("[가-힣]", wrong):
            out.append((wrong, sugg))
    return out


_ANCHOR_MIN = 3     # 이만큼 나온 고유명사(NNP)를 기준 표기로 본다
_VARIANT_MAX = 2    # 이만큼 이하로 나온 낱말만 그 변형 후보


def _jamo(ch: str) -> tuple[int, int, int]:
    s = ord(ch) - 0xAC00
    return s // 588, (s % 588) // 28, s % 28


def _shape_variant(word: str, anchor: str) -> bool:
    """같은 글자 수, 첫소리·모음은 모두 같고 받침만 2글자 이상 다르다 — '막인클'/'마이클', '폭턴'/'포터'.
    첫소리·모음까지 허용하면 표본 책 1권에서 후보 140개가 거의 다 다른 낱말이었다('포기'/'포터', '보스'/'포드')."""
    if len(word) != len(anchor):
        return False
    diff = 0
    for a, b in zip(word, anchor):
        ja, jb = _jamo(a), _jamo(b)
        if ja[:2] != jb[:2]:
            return False
        diff += ja[2] != jb[2]
    return diff >= 2


def _name_variants(text: str, token_lists) -> list[tuple[str, str]]:
    """책 안에서 자주 나온 고유명사의 드문 변형 — OCR 이 같은 이름을 몇 군데서만 잘못 읽은 것."""
    nnp: dict[str, int] = {}
    for toks in token_lists:
        for t in toks:
            if t.tag == "NNP" and len(t.form) >= 2 and re.fullmatch("[가-힣]+", t.form):
                nnp[t.form] = nnp.get(t.form, 0) + 1
    anchors = [a for a, c in nnp.items() if c >= _ANCHOR_MIN]
    heads = {(w[:len(a)], a) for w in set(re.findall("[가-힣]{2,}", text)) for a in anchors}
    return [(h, a) for h, a in heads if _shape_variant(h, a) and text.count(h) <= _VARIANT_MAX]


def find(text: str, user_dict: dict[str, str] | None = None) -> list[dict]:
    """[{wrong, suggestion, count, context}] — 많이 나온 것부터. 본문은 바꾸지 않는다."""
    if not text or not spacing.is_available():
        return []
    if user_dict is None:
        user_dict = user_typos.load()
    lines = [ln for ln in text.split("\n") if re.search("[가-힣]", ln)]
    if not lines:
        return []
    with _lock:   # 일괄 처리 작업들이 의심 목록용 Kiwi 하나를 같이 쓴다
        token_lists = list(_get().tokenize(lines, typos=_MODE))
        ocr = [(w, s) for w, s, _ in ocr_typos.candidates(lines)]   # OCR 글자 모양 혼동(구메·힘올), 별도 Kiwi
    seen: dict[tuple[str, str], dict] = {}
    cands = [c for line, toks in zip(lines, token_lists) for c in _candidates(line, toks)] + ocr
    for wrong, sugg in cands + _name_variants(text, token_lists):
        if wrong in user_dict or (wrong, sugg) in seen:
            continue
        i = text.find(wrong)
        # 제안대로 바꿔도 문맥 점수가 확실히 오르지 않으면 목록에 내지 않는다 — 사전 적용과 같은 검사.
        # 2026-12-05: 목록에서 일괄 등록된 '궁금→구글'·'밝은→반음'·'지를→쥐를' 이 결과 11권을 망쳤다.
        if i < 0 or not user_typos.improves(text, i, i + len(wrong), sugg):
            continue
        ctx = text[max(0, i - _CTX):i + len(wrong) + _CTX].replace("\n", " ")
        seen[(wrong, sugg)] = {"wrong": wrong, "suggestion": sugg,
                               "count": text.count(wrong), "context": ctx}
    return sorted(seen.values(), key=lambda r: -r["count"])


def path_for(result_path: Path) -> Path:
    return result_path.parent / SUBDIR / f"{result_path.stem}.tsv"


def save(result_path: Path, user_dict: dict[str, str] | None = None) -> tuple[Path, int]:
    """결과 파일의 의심 목록을 저장한다. (목록 경로, 항목 수)"""
    rows = find(result_path.read_text(encoding="utf-8"), user_dict)
    out = path_for(result_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{r['wrong']}\t{r['suggestion']}\t{r['count']}\t{r['context'].replace(chr(9), ' ')}\n"
                   for r in rows)
    # utf-8-sig(BOM): 엑셀은 BOM 없는 UTF-8 을 CP949 로 읽어 한글이 깨진다(2026-12-06 사용자 신고)
    out.write_text(_HEAD + "\n" + body, encoding="utf-8-sig")
    return out, len(rows)


def read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 4:
            rows.append(dict(zip(_FIELDS, (parts[0], parts[1], int(parts[2]), parts[3]))))
    return rows
