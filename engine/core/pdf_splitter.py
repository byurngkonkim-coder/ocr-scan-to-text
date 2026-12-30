"""PDF → 페이지별 PIL 이미지 분해

대용량(책 스캔) 대응:
  - DEFAULT_DPI 200 — Gemini Vision은 내부적으로 축소하므로 200이면 충분.
    300 대비 픽셀 약 0.44배 → 렌더·메모리·업로드 모두 감소.
  - iter_pdf_pages() — 전 페이지를 한 번에 메모리에 올리지 않고
    batch_size 단위로 렌더링하며 하나씩 yield (수백 페이지 책 스캔 OOM 방지).
"""
import time
from pathlib import Path
from typing import Iterator
from PIL import Image

try:
    from pdf2image import convert_from_path, pdfinfo_from_path
    from pdf2image.exceptions import PDFInfoNotInstalledError, PDFPageCountError
    PDF2IMAGE_OK = True
    _ORIG_CONVERT_FROM_PATH = convert_from_path
    _ORIG_PDFINFO_FROM_PATH = pdfinfo_from_path
except ImportError:
    PDF2IMAGE_OK = False
    convert_from_path = None
    pdfinfo_from_path = None
    _ORIG_CONVERT_FROM_PATH = None
    _ORIG_PDFINFO_FROM_PATH = None


DEFAULT_DPI = 200

# 프로그램 폴더에 같이 들어 있는 poppler — USB 로 옮긴 PC 에서도 쓴다 (make_portable.bat 가 채움)
BUNDLED_POPPLER = Path(__file__).parent.parent / "poppler"


def poppler_dir() -> Path | None:
    """poppler 실행파일 폴더: 프로그램 폴더 안 → C:\\poppler 순. 없으면 None(PATH 에 맡김)."""
    import platform
    if platform.system() != "Windows":
        return None
    for d in (BUNDLED_POPPLER, Path("C:/poppler/Library/bin")):
        if (d / "pdftoppm.exe").exists():
            return d
    return None


def _poppler_kwargs(poppler_path: str | None) -> dict:
    """Poppler 경로 kwargs 구성 (프로그램 폴더 안·Windows 기본 경로 자동 탐색)."""
    if poppler_path:
        return {"poppler_path": poppler_path}
    d = poppler_dir()
    return {"poppler_path": str(d)} if d else {}


def _require_pdf2image(pdf_path: Path) -> None:
    if not PDF2IMAGE_OK:
        raise RuntimeError(
            "pdf2image 패키지가 설치되어 있지 않습니다.\n"
            "pip install pdf2image 를 실행해 주세요."
        )
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF 파일을 찾을 수 없습니다: {pdf_path}")


# 색인(xref)이 깨져 poppler 가 못 읽는 PDF → PyMuPDF 로 만든 임시 복구 사본. 원본은 그대로 둔다.
# '아주작은습관의힘' 이 쪽수조차 못 읽어 실패였다(2026-11-11) — 복구 사본은 347쪽 모두 읽힌다
_fixed: dict[str, Path] = {}
_fix_dir: Path | None = None


def _repair(pdf_path: Path) -> Path:
    """복구 사본 경로. 복구할 수 없으면 예외."""
    global _fix_dir
    import pymupdf
    if _fix_dir is None:
        import atexit, shutil, tempfile
        _fix_dir = Path(tempfile.mkdtemp(prefix="ocr_pdf_repair_"))
        atexit.register(shutil.rmtree, _fix_dir, ignore_errors=True)
    out = _fix_dir / f"{len(_fixed)}_{pdf_path.name}"
    with pymupdf.open(pdf_path) as doc:
        # 덜 복사된 파일은 복구해도 뒤쪽이 '내용 없는 쪽'으로만 남는다(347쪽 중 246~347쪽) —
        # 그대로 처리하면 그만큼 빠진 결과가 '완료'가 된다. 빈 면지 한두 장은 넘긴다
        hollow = [i + 1 for i in range(doc.page_count) if not doc[i].get_contents()]
        if len(hollow) > 2:
            raise ValueError(
                f"PDF 파일이 손상되어 {doc.page_count}쪽 중 {len(hollow)}쪽"
                f"({hollow[0]}~{hollow[-1]}쪽 사이)의 내용이 없습니다. "
                "파일이 끝까지 복사·내려받기되지 않은 것으로 보입니다 — 원본을 다시 받아 넣어 주세요.")
        doc.save(out, garbage=1)
    return out


def _source(pdf_path: Path) -> Path:
    """그릴 때 쓸 경로 — count_pages 가 복구 사본을 만들었으면 그 사본."""
    return _fixed.get(str(pdf_path), pdf_path)


def count_pages(pdf_path: str | Path, poppler_path: str | None = None) -> int:
    """렌더링 없이 PDF 총 페이지 수만 조회 (메모리·시간 거의 0).
    poppler 가 못 읽는 PDF 는 복구 사본을 만들어 다시 센다(이후 그리기도 그 사본으로)."""
    pdf_path = Path(pdf_path)
    _require_pdf2image(pdf_path)
    kw = _poppler_kwargs(poppler_path)
    try:
        try:
            info = pdfinfo_from_path(str(pdf_path), **kw)
            _fixed.pop(str(pdf_path), None)      # 같은 자리에 멀쩡한 파일이 다시 놓였으면 원본을 쓴다
        except PDFPageCountError as e:
            try:
                fixed = _fixed.get(str(pdf_path)) or _repair(pdf_path)
                info = pdfinfo_from_path(str(fixed), **kw)
            except (PDFInfoNotInstalledError, ValueError):   # ValueError — _repair 의 '내용 없는 쪽' 안내
                raise
            except Exception:
                raise ValueError(f"PDF 페이지 수를 읽을 수 없습니다: {e}")
            if str(pdf_path) not in _fixed:
                print(f"[pdf_splitter] 색인이 깨진 PDF — 임시 복구 사본으로 읽습니다: {pdf_path.name}")
            _fixed[str(pdf_path)] = fixed
        return int(info.get("Pages", 0))
    except PDFInfoNotInstalledError:
        raise RuntimeError(
            "Poppler가 설치되어 있지 않거나 PATH에 없습니다.\n"
            "https://github.com/oschwartz10612/poppler-windows/releases"
        )


def split_pdf(
    pdf_path: str | Path,
    dpi: int = DEFAULT_DPI,
    poppler_path: str | None = None,
) -> list[Image.Image]:
    """
    PDF를 페이지별 PIL 이미지 리스트로 변환 (전 페이지 일괄 — 소용량 전용).
    대용량은 iter_pdf_pages() 사용 권장.
    """
    pdf_path = Path(pdf_path)
    _require_pdf2image(pdf_path)
    kwargs = {"dpi": dpi, **_poppler_kwargs(poppler_path)}
    count_pages(pdf_path, poppler_path)      # 못 읽는 PDF 면 여기서 복구 사본이 생긴다
    src = _source(pdf_path)
    if poppler_path is None and convert_from_path is _ORIG_CONVERT_FROM_PATH:
        try:
            import pymupdf
            from core import ocr_core
            with pymupdf.open(str(src)) as doc:
                return [ocr_core.extract_pdf_page_pil(doc, i, dpi=dpi) for i in range(doc.page_count)]
        except Exception:
            pass
    try:
        return convert_from_path(str(src), **kwargs)
    except PDFInfoNotInstalledError:
        raise RuntimeError(
            "Poppler가 설치되어 있지 않거나 PATH에 없습니다.\n"
            "https://github.com/oschwartz10612/poppler-windows/releases\n"
            "설치 후 bin 폴더를 PATH에 추가해 주세요."
        )
    except PDFPageCountError as e:
        raise ValueError(f"PDF 페이지 수를 읽을 수 없습니다: {e}")


_RETRY_WAIT = 5      # 초 — 외장 드라이브 순간 끊김·절전 복귀를 기다린다
_RETRIES = 3


def _convert_batch(pdf_path: Path, dpi: int, first: int, last: int, kw: dict) -> list:
    """first~last 쪽을 그린다. 일시 실패는 다시 시도하고, 받은 장 수가 모자라면 오류로 낸다
    (모자란 채 넘기면 이후 쪽 번호가 하나씩 밀린다)."""
    err = None
    for attempt in range(_RETRIES):
        if attempt:
            time.sleep(_RETRY_WAIT * attempt)
        try:
            pages = convert_from_path(str(pdf_path), dpi=dpi, first_page=first, last_page=last, **kw)
        except Exception as e:   # pdfinfo/pdftoppm 실패(PDFPageCountError·I/O·프로세스 생성 실패)
            err = e
            continue
        if len(pages) == last - first + 1:
            return pages
        err = f"{first}~{last}쪽 중 {len(pages)}장만 그려짐"
    raise ValueError(f"PDF {first}~{last}쪽을 그리지 못했습니다({_RETRIES}회 시도): {err}")


def _try_pymupdf_pages(pdf_path: Path, dpi: int, first: int, last: int) -> Iterator[Image.Image] | None:
    """PyMuPDF 로 PDF 쪽을 직접 추출한다(단일 전면 이미지는 리샘플링 없이 30~40ms/쪽)."""
    try:
        import pymupdf
        from core import ocr_core
    except ImportError:
        return None
    try:
        doc = pymupdf.open(str(pdf_path))
    except Exception:
        return None

    def _gen() -> Iterator[Image.Image]:
        try:
            for p in range(first, last + 1):
                yield ocr_core.extract_pdf_page_pil(doc, p - 1, dpi=dpi)
        finally:
            doc.close()

    return _gen()


def iter_pdf_pages(
    pdf_path: str | Path,
    dpi: int = DEFAULT_DPI,
    poppler_path: str | None = None,
    batch_size: int = 8,
    first_page: int = 1,
    last_page: int | None = None,
) -> Iterator[Image.Image]:
    """
    PDF 페이지를 batch_size 단위로 렌더링하며 하나씩 yield.

    한 번에 최대 batch_size 페이지만 메모리에 존재 → 수백 페이지 책 스캔도
    메모리 사용량이 일정하게 유지된다 (전 페이지 일괄 렌더 시의 OOM 방지).
    기본 경로는 PyMuPDF 무재샘플 추출을 우선 사용하고, 실패 시 poppler 로 폴백한다.

    Args:
        first_page : 시작 페이지(1부터). 이어서 처리 시 활용.
        last_page  : 마지막 페이지(None이면 끝까지).
        batch_size : 한 번의 poppler 호출로 렌더링할 페이지 수.
    """
    pdf_path = Path(pdf_path)
    _require_pdf2image(pdf_path)
    kw = _poppler_kwargs(poppler_path)

    total = count_pages(pdf_path, poppler_path)
    pdf_path = _source(pdf_path)
    last = total if last_page is None else min(last_page, total)
    batch_size = max(1, batch_size)
    p = max(1, first_page)

    if poppler_path is None and convert_from_path is _ORIG_CONVERT_FROM_PATH and p <= last:
        fast_iter = _try_pymupdf_pages(pdf_path, dpi, p, last)
        if fast_iter is not None:
            emitted = 0
            try:
                for img in fast_iter:
                    emitted += 1
                    yield img
                return
            except Exception:
                p += emitted

    while p <= last:
        end = min(p + batch_size - 1, last)
        pages = _convert_batch(pdf_path, dpi, p, end, kw)
        for img in pages:
            yield img
        p = end + 1


def _to_rgb(img: Image.Image) -> Image.Image:
    """16비트 흑백('I;16'·'I')은 8비트로 줄이고, 투명 배경은 흰색으로 깐다 — 그냥 convert('RGB')
    하면 16비트는 하얗게 날아가고 투명 부분은 검게 나온다."""
    if img.mode in ("I;16", "I;16B", "I;16L", "I"):
        img = img.point(lambda v: v / 256).convert("L")
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.getchannel("A"))
        return bg
    return img.convert("RGB")


class _ImageFrames:
    """여러 쪽 이미지(다중 페이지 TIFF 등)를 쪽마다 필요할 때만 읽는 목록 — 300쪽 TIFF 도 메모리 일정."""

    def __init__(self, path: Path):
        self.path = path
        with Image.open(str(path)) as im:
            self.n = getattr(im, "n_frames", 1)

    def __len__(self) -> int:
        return self.n

    def __getitem__(self, i: int) -> Image.Image:
        if i < 0:
            i += self.n
        if not 0 <= i < self.n:
            raise IndexError(i)
        with Image.open(str(self.path)) as im:
            im.seek(i)
            return _to_rgb(im)


def load_image(image_path: str | Path) -> "_ImageFrames":
    """이미지 파일을 쪽 목록으로 로드(다중 페이지 TIFF 는 모든 쪽 — 예전엔 첫 쪽만 읽고 '완료')."""
    return _ImageFrames(Path(image_path))
