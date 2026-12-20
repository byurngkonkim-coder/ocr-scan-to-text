"""표·도식 보강(intent 2026-12-12) — 표·도식이 있는 쪽만 다시 받아 그 쪽 구간을 바꿔 넣는다.
보내는 쪽(Antigravity)은 가짜 답으로 바꿔 시험한다. 지켜야 할 것: 대상이 아닌 쪽은 글자 그대로, 불합격 응답은 받지 않는다,
고치기 전 사본을 남긴다, 보관분으로 다시 끼울 때는 다시 보내지 않는다."""
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import figure_enrich, page_store, storage_manager
from core.types import OCREngine, PageResult
from tools import agy_enrich

_S5 = "다섯째 쪽의 본문 문장이다. 이 문장은 다음 쪽으로 넘어가서 끝난다."
_S6 = "표가 있는 쪽의 첫 온전한 문장이다. 구분 수출 수입 건수 10 20\n\n마지막 문장은 일곱째 쪽에서 끝이 난다."
_S7 = "일곱째 쪽 본문이다. 여기는 표도 도식도 없는 쪽이라 그대로 남아야 한다."
_MD = f"> **문서 정보** — 시험\n\n# 제1장 시험\n\n[p.5]\n{_S5}\n[p.6]\n{_S6}\n[p.7]\n{_S7}\n"
_RAW = {
    5: "제1장 시험\n다섯째 쪽의 본문 문장이다. 이 문장은 다음 쪽으로",
    6: "넘어가서 끝난다. 표가 있는 쪽의 첫 온전한 문장이다.\n마지막 문장은 일곱째",
    7: "쪽에서 끝이 난다. 일곱째 쪽 본문이다. 여기는 표도 도식도 없는 쪽이라 그대로 남아야 한다.",
}
_TABLE = "| 구분 | 수출 | 수입 |\n|---|---|---|\n| 건수 | 10 | 20 |"
_G6 = f"넘어가서 끝난다. 표가 있는 쪽의 첫 온전한 문장이다.\n\n{_TABLE}\n\n마지막 문장은 일곱째"


def _pages(figs=(6,)):
    return [PageResult(page_num=n, raw_text=t, corrected_text="", engine=list(OCREngine)[0], confidence=90.0,
                       figures=["[표 1]\n| 구분 | 수출 | 수입 |\n| 건수 | 10 | 20 |"] if n in figs else [])
            for n, t in _RAW.items()]


def _env(tmp_path, monkeypatch, answers, figs=(6,)):
    """→ (결과 파일, 보낸 질문 목록). answers: 차례로 돌려줄 p6 글(묶음 하나에 한 쪽)."""
    res = tmp_path / "02_결과"
    res.mkdir()
    up = tmp_path / "uploads"
    up.mkdir()
    md = res / "20261212_000000_책_저자.md"
    md.write_text(_MD, encoding="utf-8")
    monkeypatch.setattr(storage_manager, "page_file_path", lambda p: up / f"{Path(p).stem}_쪽원문.json")
    page_store.save(storage_manager.page_file_path(md), _pages(figs), {"source": "책_저자.pdf", "total_pages": 9})
    monkeypatch.setattr(figure_enrich, "BACKUP_ROOT", tmp_path / "_백업")
    monkeypatch.setattr(figure_enrich, "find_pdf", lambda md_path, meta: tmp_path / "책_저자.pdf")
    monkeypatch.setattr(figure_enrich, "_render", lambda pdf, n: Image.new("RGB", (40, 60), "white"))
    monkeypatch.setattr(figure_enrich, "_after_write", lambda md_path, text: None)
    monkeypatch.setattr(figure_enrich, "page_count", lambda pdf: 9)
    monkeypatch.setattr(agy_enrich, "WORK", tmp_path / "작업")
    monkeypatch.setattr(agy_enrich, "IMG_ROOT", tmp_path / "그림")
    calls = []
    left = list(answers)

    def ask(q, model):
        calls.append(q.read_text(encoding="utf-8"))
        return f"=== p6 ===\n{left.pop(0)}\n"
    monkeypatch.setattr(agy_enrich, "ask_agy", ask)
    return md, calls


def test_targets_are_pages_with_detected_figures():
    assert figure_enrich.targets(_pages(figs=(6, 7))) == [6, 7]
    assert figure_enrich.targets(_pages(figs=())) == []


def _plain(n, text):
    return PageResult(page_num=n, raw_text=text, corrected_text="", engine=list(OCREngine)[0],
                      confidence=90.0, figures=[])


def test_targets_add_pages_the_detector_missed():
    """숫자로경영하라 1·2·3(2026-12-13): 표 쪽 28곳 중 24곳을 감지가 놓쳤다. 표·그림 제목 줄('●…' '<표 1>')이나
    짧은 숫자 줄이 몰린 쪽도 대상이다. 본문 속 낱개 숫자·글머리표 문단은 대상이 아니다."""
    table = "\n".join(f"{y} 3,{y % 7}01 4.0{y % 9}" for y in range(2005, 2011))
    pages = [
        _plain(1, "본문 문장이다. 2005년에 30% 올랐다.\n• 이 문단은 글머리표로 시작하지만 제목이 아니라 꽤 긴 본문 문장이다. 계속 이어진다."),
        _plain(2, "본문\n●마이크로소프트의 배당금 지급 성향\n회계연도"),
        _plain(3, "본문\n<표 1>전형적인 키코계약의 예"),
        _plain(4, "본문\n<그림1>금호아시아나의 대우건설 인수(2006년)"),
        _plain(5, "본문\n" + table + "\n" + table),
    ]
    assert figure_enrich.targets(pages) == [2, 3, 4, 5]


def test_book_outside_results_finds_pdf_above_and_keeps_cache_local(tmp_path, monkeypatch):
    """F:\\…\\00_MD재처리\\X.md 의 원본은 F:\\…\\X.pdf(위 폴더나 그 하위 폴더) — 보관분은 F: 가 아니라
    이 프로그램의 02_결과/_재처리/_표도식 에 둔다(2026-12-13)."""
    lib = tmp_path / "F" / "책장"
    (lib / "00_MD재처리").mkdir(parents=True)
    (lib / "경영").mkdir()
    (lib / "경영" / "책_저자.pdf").write_bytes(b"%PDF")
    md = lib / "00_MD재처리" / "20261020_000000_책_저자.md"
    monkeypatch.setattr(figure_enrich, "INPUT_DIR", tmp_path / "없음")
    monkeypatch.setattr(figure_enrich.storage_manager, "load_history", lambda: [])
    assert figure_enrich.find_pdf(md, {"source": "책_저자.pdf"}) == lib / "경영" / "책_저자.pdf"
    keep = tmp_path / "02_결과" / "_재처리" / "_표도식"
    monkeypatch.setattr(figure_enrich, "CACHE_DIR", keep)
    assert figure_enrich.cache_path(md) == keep / f"{md.stem}.json"


def test_same_book_cache_is_reused_without_sending(tmp_path, monkeypatch):
    """02_결과 에서 이미 받은 쪽은 F: 사본(이름 앞 시각만 다름)에서 다시 보내지 않는다 — 같은 PDF 같은 쪽."""
    res = tmp_path / "02_결과"
    monkeypatch.setattr(figure_enrich, "CACHE_DIR", res / "_재처리" / "_표도식")
    figure_enrich._write_cache(res / "20261212_000000_책_저자.md", {"6": {"md": "표"}, "9": {"fail": "짧음"}})
    other = tmp_path / "F" / "00_MD재처리" / "20261020_111111_책_저자.md"
    assert figure_enrich._read_cache(other) == {"6": {"md": "표"}}
    figure_enrich._write_cache(other, {"7": {"md": "새"}})
    assert figure_enrich._read_cache(other) == {"6": {"md": "표"}, "7": {"md": "새"}}


def test_only_target_page_is_replaced_and_neighbours_stay(tmp_path, monkeypatch):
    md, calls = _env(tmp_path, monkeypatch, [_G6])
    row = agy_enrich.run_book(md)
    out = md.read_text(encoding="utf-8")
    assert len(calls) == 1 and row["합격"] == 1 and not row["불합격"]
    # 앞뒤 쪽과 머리말은 글자 그대로
    assert out.startswith(f"> **문서 정보** — 시험\n\n# 제1장 시험\n\n[p.5]\n{_S5}\n[p.6]\n")
    assert out.endswith(f"\n[p.7]\n{_S7}\n")
    seg = out.split("[p.6]\n")[1].split("\n[p.7]")[0]
    # 표가 표로 들어가고, 쪽 경계에 걸친 문장은 한 번씩만 — 앞 문장 꼬리는 앞 쪽에, 뒤 문장은 옛 글 그대로
    assert _TABLE in seg and "구분 수출 수입 건수" not in seg
    assert seg.startswith("표가 있는 쪽의 첫 온전한 문장이다.")
    assert seg.endswith("마지막 문장은 일곱째 쪽에서 끝이 난다.")
    assert out.count("넘어가서 끝난다") == 1 and out.count("마지막 문장은 일곱째") == 1


def test_backup_kept_and_cache_reused_without_gemini(tmp_path, monkeypatch):
    md, calls = _env(tmp_path, monkeypatch, [_G6])
    agy_enrich.run_book(md)
    first = md.read_text(encoding="utf-8")
    backups = list((tmp_path / "_백업").glob("*/*.md"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == _MD
    assert "표도식보강_" in backups[0].parent.name
    # 다시 실행 — 보관분이 있어 Gemini 를 부르지 않고 결과도 같다
    row = agy_enrich.run_book(md)
    assert len(calls) == 1 and row["보낼"] == 0 and md.read_text(encoding="utf-8") == first
    # 재처리로 옛 글로 돌아간 뒤에도 보관분만으로 다시 끼운다
    md.write_text(_MD, encoding="utf-8")
    row = figure_enrich.resplice(md)
    assert len(calls) == 1 and row["done"] == [6] and md.read_text(encoding="utf-8") == first


@pytest.mark.parametrize("resp, why", [
    ("", "답에 이 쪽이 없음"),
    ("표가 있는 쪽", "글자"),                                     # 분량 부족
    ("전혀 다른 내용을 길게 지어낸 글이다. " * 6, "글자"),            # 읽은 글자와 안 맞음
])
def test_bad_response_leaves_page_untouched(tmp_path, monkeypatch, resp, why):
    md, calls = _env(tmp_path, monkeypatch, [resp, resp])
    row = agy_enrich.run_book(md)
    assert md.read_text(encoding="utf-8") == _MD
    assert row["합격"] == 0 and why in row["불합격"][6]
    assert not (tmp_path / "_백업").exists()        # 바뀐 것이 없으면 사본도 만들지 않는다


def test_plan_counts_pages_to_send(tmp_path, monkeypatch):
    md, calls = _env(tmp_path, monkeypatch, [_G6], figs=(6, 7))
    p = figure_enrich.plan(md)
    assert p["targets"] == 2 and p["to_send"] == 2 and not p["skip"]
    figure_enrich._write_cache(md, {"6": {"md": _G6}})
    assert figure_enrich.plan(md)["to_send"] == 1


def test_no_page_file_means_no_target(tmp_path, monkeypatch):
    md, calls = _env(tmp_path, monkeypatch, [])
    storage_manager.page_file_path(md).unlink()
    assert figure_enrich.plan(md)["skip"]
    row = agy_enrich.run_book(md)
    assert len(calls) == 0 and "건너뜀" in row["상태"] and md.read_text(encoding="utf-8") == _MD


def test_shifted_pages_of_the_same_book_are_not_borrowed(tmp_path, monkeypatch):
    """간지를 지운 PDF 로 다시 OCR 하면 쪽 번호가 밀린다 — 옛 결과의 보관분을 번호만 보고 끼우면 엉뚱한 쪽이 바뀐다."""
    md, _ = _env(tmp_path, monkeypatch, [])
    old = md.with_name("20261112_000000_책_저자.md")
    figure_enrich._write_cache(old, {"6": {"md": _G6}, "7": {"md": _G6}})     # 7 은 이 책의 6쪽 글
    assert list(figure_enrich._read_cache(md)) == ["6"]


def test_apply_cached_on_fresh_text_needs_no_gemini(tmp_path, monkeypatch):
    """재처리·다시 만들기가 새로 만든 글(옛 글)에 보관분을 다시 끼운다 — 파일은 건드리지 않고 글만 돌려준다."""
    md, calls = _env(tmp_path, monkeypatch, [_G6])
    agy_enrich.run_book(md)
    enriched = md.read_text(encoding="utf-8")
    text, rep = figure_enrich.apply_cached(_MD, md)
    assert text == enriched and rep["done"] == [6] and len(calls) == 1
    # 보관분이 없는 책은 그대로
    other = md.with_name("20261212_000001_다른책.md")
    assert figure_enrich.apply_cached(_MD, other) == (_MD, {"done": [], "skipped": {}})


def test_code_fence_stripped():
    assert figure_enrich._unfence("```markdown\n본문\n```") == "본문"


def test_cache_file_is_valid_json(tmp_path, monkeypatch):
    md, _ = _env(tmp_path, monkeypatch, [_G6])
    agy_enrich.run_book(md)
    data = json.loads(figure_enrich.cache_path(md).read_text(encoding="utf-8"))
    assert _TABLE in data["6"]["md"]


# ── 2026-12-19: 도식이 MD 보기 화면에서 한 문단으로 뭉개지던 것, 감지가 놓친 그림 제목 ──

_DIAGRAM = "앞 문단이다.\n\n[도식]\n팀장\n├─ 개발\n└─ 운영\n\n[연결]\n팀장 -> 개발\n팀장 -> 운영\n(도식 원본: PDF 6쪽)\n\n뒤 문단이다."


def test_diagram_goes_into_a_code_box_once():
    out = figure_enrich.fence_diagrams(_DIAGRAM)
    assert out == ("앞 문단이다.\n\n[도식]\n```mermaid\nflowchart TD\n  n1[\"팀장\"] --> n2[\"개발\"]\n  n1 --> n3[\"운영\"]\n```\n"
                   "(도식 원본: PDF 6쪽)\n\n뒤 문단이다.")
    assert figure_enrich.fence_diagrams(out) == out


def test_diagram_without_edges_boxes_only_itself():
    """[연결] 이 없는 도식은 첫 빈 줄까지만 — 뒤 본문과 다음 쪽 도식은 상자에 들어가지 않는다."""
    text = "[도식]\n가 → 나\n\n본문 문단이다.\n[p.7]\n[도식]\n다 → 라\n\n[연결]\n다 -> 라\n\n끝 문단이다."
    out = figure_enrich.fence_diagrams(text)
    assert "```text\n가 → 나\n```\n\n본문 문단이다.\n[p.7]" in out
    assert 'n1["다"] --> n2["라"]' in out and out.endswith("```\n\n끝 문단이다.")
    assert figure_enrich.fence_diagrams("도식이 없는 글\n[연결] 이라는 말") == "도식이 없는 글\n[연결] 이라는 말"


def test_enriching_twice_with_a_diagram_changes_nothing(tmp_path, monkeypatch):
    answer = _G6.replace(_TABLE, _TABLE + "\n\n[도식]\n수출 → 수입\n\n[연결]\n수출 -> 수입")
    md, calls = _env(tmp_path, monkeypatch, [answer])
    agy_enrich.run_book(md, model="flash")
    first = md.read_text(encoding="utf-8")
    assert 'n1["수출"] --> n2["수입"]' in first and first.count("<!-- 표 p6-1 -->") == 1 and first.count("```") == 2
    assert first.count("(도식 원본: PDF 6쪽)") == 1 and "[연결]" not in first
    agy_enrich.run_book(md, model="flash")
    assert md.read_text(encoding="utf-8") == first and len(calls) == 1


@pytest.mark.parametrize("line, hit", [
    ("그림 3-15 경영실적 분석의 기본 순서", True), ("[그림 4-1]프로세스 경영 구축 방법론 프레임워크", True),
    ("<도표2-11 이베이의 진화-성공과 실패>", True), ("[그림1-1]성장경로에따른사회 구분", True),
    ("그림 12-2 정보기획팀의 조직 구성", True), ("도표4-5 가격표", True),
    # 그림을 가리키는 본문 문장은 제목이 아니다
    ("그림 19-2에서 나일사하라어족의 분포 지역이 분산되어 있는 것도", False),
    ("[그림9-5는위험발생확률과 관리의 기준을정하기 위한 그래프이다.", False),
    ("[그림6-10] 참조)를 사용해, 고객 만족도(3개 지표)와", False),
    ("<도표11-7> 같은 도표들은 굉장히 많은 데이터를 바탕으로", False),
    ("그림을 그리는 사람은 많다", False),
])
def test_numbered_figure_title_makes_the_page_a_target(line, hit):
    assert bool(figure_enrich.targets([_plain(1, "본문 문장이다.\n" + line)])) is hit


def test_out_folder_keeps_the_original_file(tmp_path, monkeypatch):
    md, _ = _env(tmp_path, monkeypatch, [_G6])
    out = tmp_path / "다른 폴더"
    agy_enrich.run_book(md, out_dir=out)
    assert md.read_text(encoding="utf-8") == _MD and _TABLE in (out / md.name).read_text(encoding="utf-8")
    assert not (tmp_path / "_백업").exists()


_FP = "앞 쪽 끝 문단은 단위작업을 나타내는 분기점 노드를 가지고 상호관계를 화살표로 잇는 방법을 설명한다."
_FN = "형상관리 착수 활동은 계획 수립과 문서화 그리고 자원 확보와 훈련 설정으로 이루어진 과정을 말한다."


def test_result_is_rebuilt_from_the_saved_base(tmp_path, monkeypatch):
    """다시 끼울 때는 고친 글이 아니라 보강 전 글에서 만든다. 사람이 고친 결과는 덮어쓰지 않는다."""
    md, _ = _env(tmp_path, monkeypatch, [_G6])
    agy_enrich.run_book(md)
    first = md.read_text(encoding="utf-8")
    assert figure_enrich._base_of(md, first) == _MD
    figure_enrich.resplice(md)
    assert md.read_text(encoding="utf-8") == first
    md.write_text(first + "\n손으로 적은 메모\n", encoding="utf-8")
    figure_enrich.resplice(md)
    out = md.read_text(encoding="utf-8")
    assert "손으로 적은 메모" in out and out.count(_TABLE) == 1


def test_unfit_or_list_heavy_diagrams_keep_the_received_drawing():
    axis = "[도식]\n고 | 별 | 저\n[연결]\n별 -> 개\n\n뒤 글"
    out = figure_enrich.fence_diagrams(axis)
    assert "mermaid" not in out and "고 | 별 | 저" in out and "별 -> 개" in out and out.endswith("뒤 글")
    heavy = "[도식]\n비용관리 → 원가산정\n  • 자원요구사항과 단위원가\n  • 프로젝트 경험과 관련기록\n[연결]\n비용관리 -> 원가산정\n\n뒤 글"
    out = figure_enrich.fence_diagrams(heavy)
    assert "```mermaid" in out and "```text\n비용관리 → 원가산정\n  • 자원요구사항" in out and out.endswith("뒤 글")
    assert figure_enrich.fence_diagrams(out) == out
