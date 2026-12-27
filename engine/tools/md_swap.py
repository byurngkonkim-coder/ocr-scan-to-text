"""MD 일괄 개선 도구 — 교체: 옛 MD 를 C: 휴지통에 확실히 남긴 뒤에만 새 MD 로 덮어쓴다.

책이 있는 이동식 디스크(exFAT)에는 휴지통이 없어 바로 지우면 되살릴 수 없다. 그래서 책마다 이 순서로만 한다:
C: 사본 → SHA256 대조 → 사본을 휴지통으로 → 휴지통 안의 파일을 다시 대조 → 새 MD 를 옆에 쓰고 대조 → 바꿔 넣기 → 다시 대조.
한 단계라도 어긋나면 그 책은 건드리지 않는다.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import struct
import time
from ctypes import wintypes
from pathlib import Path


class SwapError(RuntimeError):
    pass


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class _FileOp(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def to_recycle_bin(path: Path) -> None:
    """탐색기의 '삭제' 와 같다(되돌리기 가능). 휴지통에 못 들어가면 뒤의 확인에서 걸린다."""
    delete, undo, quiet = 3, 0x40, 0x4 | 0x10 | 0x400
    op = _FileOp(None, delete, str(path) + "\0", None, undo | quiet, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if code or op.fAnyOperationsAborted or Path(path).exists():
        raise SwapError(f"휴지통으로 보내지 못했습니다(코드 {code})")


def find_in_bin(original: Path) -> Path | None:
    """휴지통에서 원래 경로가 original 인 파일. $I… 에 원래 경로가, 짝인 $R… 에 내용이 들어 있다."""
    root = Path(original.anchor) / "$Recycle.Bin"
    want, found = os.path.normcase(str(original)), []
    try:
        users = [d for d in root.iterdir() if d.is_dir()]
    except OSError:
        return None
    for user in users:
        try:
            infos = [p for p in user.iterdir() if p.name.startswith("$I")]
        except OSError:                      # 다른 사용자의 휴지통
            continue
        for p in infos:
            try:
                b = p.read_bytes()
            except OSError:
                continue
            if len(b) < 28:
                continue
            name = b[28:28 + 2 * struct.unpack_from("<I", b, 24)[0]] if b[0] == 2 else b[24:]
            body = p.with_name("$R" + p.name[2:])
            if os.path.normcase(name.decode("utf-16-le", "ignore").split("\0")[0]) == want and body.exists():
                found.append((struct.unpack_from("<Q", b, 16)[0], body))
    return max(found)[1] if found else None


def swap(old: Path, new: Path, old_sha: str, new_sha: str, stage: Path,
         recycle=to_recycle_bin, find=find_in_bin) -> dict:
    """old 를 new 로 바꾼다. old_sha·new_sha 는 판정할 때의 지문 — 그 뒤에 바뀐 파일은 교체하지 않는다.
    stage: C: 의 빈 폴더(사본을 잠깐 두는 곳). → {휴지통 경로, 원래 사본 경로}"""
    old, new = Path(old), Path(new)
    if not old.exists() or sha(old) != old_sha:
        raise SwapError("옛 MD 가 판정한 뒤에 바뀌었습니다 — 다시 진단하세요")
    if not new.exists() or sha(new) != new_sha:
        raise SwapError("새 MD 가 판정한 뒤에 바뀌었습니다 — 다시 개선하세요")
    stage.mkdir(parents=True, exist_ok=True)
    copy = stage / old.name
    if copy.exists():
        raise SwapError(f"사본 자리에 같은 이름이 있습니다: {copy}")
    shutil.copy2(old, copy)
    if sha(copy) != old_sha:
        raise SwapError("C: 사본이 원본과 다릅니다")
    recycle(copy)
    kept = None
    for _ in range(10):                      # 휴지통 목록에 나타나는 데 잠깐 걸릴 수 있다
        kept = find(copy)
        if kept:
            break
        time.sleep(.3)
    if kept is None or sha(kept) != old_sha:
        raise SwapError("휴지통에서 옛 MD 를 확인하지 못했습니다 — 교체하지 않았습니다")
    tmp = old.with_name(old.name + ".새것")
    try:
        shutil.copyfile(new, tmp)
        if sha(tmp) != new_sha:
            raise SwapError("새 MD 를 옮겨 쓴 것이 다릅니다 — 교체하지 않았습니다")
        os.replace(tmp, old)
    finally:
        tmp.unlink(missing_ok=True)
    if sha(old) != new_sha:
        shutil.copyfile(kept, old)
        raise SwapError("덮어쓴 뒤 내용이 달라 옛 MD 로 되돌렸습니다")
    return {"bin": str(kept), "copy": str(copy)}
