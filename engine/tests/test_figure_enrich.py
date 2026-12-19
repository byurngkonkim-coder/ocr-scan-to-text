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


def test_page_without_mark_is_skipped(tmp_path, monkeypatch):
    """쪽 표지가 없는 쪽은 구간을 알 수 없다 — 보내지도 고치지도 않는다."""
    md, calls = _env(tmp_path, monkeypatch, [_G6])
    text = _MD.replace("[p.6]\n", "")
    md.write_text(text, encoding="utf-8")
    row = agy_enrich.run_book(md)
    assert len(calls) == 0 and md.read_text(encoding="utf-8") == text and row["보낼"] == 0


def test_segment_swallowing_next_page_is_skipped(tmp_path, monkeypatch):
    """다음 쪽 표지가 없어 구간에 뒤 쪽 글이 섞여 있으면 통째로 바꾸지 않는다(뒤 쪽 글 소실 방지)."""
    md, calls = _env(tmp_path, monkeypatch, [_G6], figs=(5,))
    text = _MD.replace("[p.6]\n", "")
    md.write_text(text, encoding="utf-8")
    row = agy_enrich.run_book(md)
    assert len(calls) == 0 and md.read_text(encoding="utf-8") == text and row["보낼"] == 0


def test_table_only_page_without_mark_is_not_swallowed(tmp_path, monkeypatch):
    """표만 있는 쪽은 판독 원문이 자리표시뿐이라 쪽 표지가 없고 표가 앞 구간에 들어 있다 — 앞 쪽을 바꾸면
    그 표가 사라진다(실물: 서술편 235·406쪽, 매킨지 110쪽 표 29줄). 표 기록도 '뒤 쪽 글'로 보고 건너뛴다."""
    md, calls = _env(tmp_path, monkeypatch, [_G6])
    table7 = "| 품목 | 단가 | 수량 |\n| --- | --- | --- |\n| 원단 | 300 | 50 |"
    text = _MD.replace(f"[p.7]\n{_S7}\n", f"{table7}\n")
    md.write_text(text, encoding="utf-8")
    pages = _pages()
    pages[2].raw_text, pages[2].figures = "⟨TABLE:7-1⟩", [f"[표 1]\n{table7}"]
    page_store.save(storage_manager.page_file_path(md), pages, {"source": "책_저자.pdf", "total_pages": 9})
    assert figure_enrich.plan(md)["to_send"] == 0
    row = agy_enrich.run_book(md)
    assert len(calls) == 0 and md.read_text(encoding="utf-8") == text and row["보낼"] == 0
    # 보관분이 이미 있어도(고치기 전에 받은 쪽) 다시 끼울 때 표를 지우지 않는다
    figure_enrich._write_cache(md, {"6": {"md": _G6}})
    assert table7 in figure_enrich.apply_cached(text, md)[0]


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


def test_headings_follow_old_result_and_diagram_gets_page_note():
    old = "## 5. 포워더 지정\n\n본문 한 줄이다.\n"
    new = "# 5. 포워더 지정\n\n### 엉뚱한 제목\n\n본문 한 줄이다.\n\n[도식]\n수출자 → 포워더\n\n[연결]\n수출자 -> 포워더\n"
    out = figure_enrich._finish(new, old, 26)
    lines = out.split("\n")
    assert "## 5. 포워더 지정" in lines and "# 5. 포워더 지정" not in lines
    assert "**엉뚱한 제목**" in lines and not any(l.startswith("### ") for l in lines)
    assert lines[lines.index("수출자 -> 포워더") + 1] == "(도식 원본: PDF 26쪽)"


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


def test_form_page_head_left_in_previous_segment_is_not_duplicated():
    """실물(온오프라인무역실무 184쪽 운임 청구서): 문장 끝이 없는 서식 쪽은 첫머리가 길게 앞 구간에 남아 있고,
    받은 글에서는 표 안으로 들어가 자리가 다르다 — 앞 구간의 그 몫을 떼지 않으면 같은 글이 두 번 나온다.
    구간 끝의 짧은 조각('110,000')은 받은 표의 칸이므로 떼지 않는다."""
    form = "거래처 Edu Tradehub 서울시 강남구 논현동 ABC 빌딩 담당자 최규삼님"
    text = (f"[p.183]\n앞 쪽 본문 문장이다. {form}\n[p.184]\n운임명 단가 PICK UP CHARGE 70,000\n\n"
            "110,000 분할선적의 의미와 실무적인 예를 설명한다.\n[p.185]\n다음 쪽 본문이다.\n")
    raw = {183: "앞 쪽 본문 문장이다.", 184: f"{form}\n운임명 단가 PICK UP CHARGE 70,000 청구금액 110,000",
           185: "분할선적의 의미와 실무적인 예를 설명한다. 다음 쪽 본문이다."}
    new = ("| 거래처 | Edu Tradehub 서울시 강남구 논현동 ABC 빌딩 |\n|---|---|\n| 담당자 | 최규삼님 |\n\n"
           "| 운임명 | 단가 |\n|---|---|\n| PICK UP CHARGE | 70,000 |\n| 청구금액 | 110,000 |")
    out, rep = figure_enrich.splice(text, {184: new}, raw)
    assert rep["done"] == [184]
    assert out.count("최규삼님") == 1 and out.count("논현동") == 1
    assert out.startswith("[p.183]\n앞 쪽 본문 문장이다.\n[p.184]\n| 거래처 |")
    assert "| 청구금액 | 110,000 |" in out
    assert out.endswith("분할선적의 의미와 실무적인 예를 설명한다.\n[p.185]\n다음 쪽 본문이다.\n")
    assert figure_enrich.splice(out, {184: new}, raw)[0] == out        # 다시 끼워도 같다


def test_next_page_head_removed_by_cleaning_does_not_eat_this_page():
    """실물(온오프라인무역실무 184→185쪽): 다음 쪽 판독 원문은 '3-7강'으로 시작하는데 정제본에는 그 번호표가 없다.
    쪽 경계를 그 글자 수만큼 앞으로 잡으면 이 쪽 끝 글자('110,000')가 잘린다."""
    text = ("[p.184]\n운임명 단가 PICK UP CHARGE 70,000\n\n"
            "110,000 분할선적, 환적, 적하보험에 대한 이해 분할선적의 의미와 실무적인 예를 차례로 설명한다.\n"
            "[p.185]\n다음 쪽 본문이다.\n")
    raw = {184: "운임명 단가 PICK UP CHARGE 70,000 청구금액 110,000",
           185: "3-7강\n분할선적,환적,적하보험에대한이해\n분할선적의 의미와 실무적인 예를 차례로 설명한다. 다음 쪽 본문이다."}
    new = "| 운임명 | 단가 |\n|---|---|\n| PICK UP CHARGE | 70,000 |\n| 청구금액 | 110,000 |"
    out, rep = figure_enrich.splice(text, {184: new}, raw)
    assert rep["done"] == [184]
    assert "\n\n분할선적, 환적, 적하보험에 대한 이해" in out and "000 분할선적" not in out
    assert out.count("110,000") == 1


def test_two_enriched_pages_in_a_row_do_not_repeat_the_second_head():
    """실물(온오프라인무역실무 159→160쪽): 앞 쪽도 보강된 쪽이면 그 끝에 이어 둔 '다음 쪽 첫머리'가
    다음 쪽 받은 글(표 안, 자리 다름)과 겹친다 — 앞 쪽 끝에서 뗀다."""
    head = "CIF Cost Insurance and Freight 조건의 의미와 비용 분기점"
    text = (f"[p.159]\n단점 표의 옛 글이다 포워더 지정을 수입자가 한다 {head}\n"
            "[p.160]\n운임과 보험료를 수출자가 낸다.\n[p.161]\n다음 쪽 본문이다.\n")
    raw = {159: "단점 표의 옛 글이다 포워더 지정을 수입자가 한다",
           160: f"{head}\n운임과 보험료를 수출자가 낸다.", 161: "다음 쪽 본문이다."}
    new = {159: "| 단점 | 포워더 지정을 수입자가 한다 |\n|---|---|\n| 표의 | 옛 글이다 |",
           160: "| 조건 | CIF Cost Insurance and Freight |\n|---|---|\n| 의미와 비용 분기점 | 운임과 보험료를 수출자가 낸다. |"}
    out, rep = figure_enrich.splice(text, new, raw)
    assert rep["done"] == [159, 160]
    assert out.count("Cost Insurance and Freight") == 1 and out.count("포워더 지정") == 1
    assert figure_enrich.splice(out, new, raw)[0] == out


def test_page_top_table_sitting_before_the_mark_is_not_repeated():
    """실물(어려운무역실무 서술편 203→204쪽): 쪽 맨 위 표는 옛 결과에서 쪽 표지 앞(앞 쪽 구간 끝)에 놓인다.
    그 표와 뒤따르는 제목까지가 이 쪽 글이므로, 받은 글로 바꿀 때 앞 구간에서 떼야 표가 두 번 나오지 않는다.
    제목 줄은 '##' 만 남기지 않고 받은 글 쪽에 제목으로 살린다."""
    table = "| 부화인 | 주화인을 보조하여 표시 |\n| --- | --- |\n| 중량표시 | 순중량과 총중량을 표기 |"
    text = ("[p.203]\n앞 쪽 본문이 여기서 끝난다.\n\n" + table + "\n\n## 15.분할선적과 할부선적의 차이점\n\n"
            "[p.204]\n분할선적과 할부선적의 차이는 선적 일정이 잡혀 있느냐로 나뉜다.\n[p.205]\n다음 쪽 본문이다.\n")
    raw = {203: "앞 쪽 본문이 여기서 끝난다.",
           204: "\n⟨TABLE:204-1⟩\n\n15.분할선적과할부선적의차이점\n분할선적과 할부선적의 차이는 선적 일정이 잡혀 있느냐로 나뉜다.",
           205: "다음 쪽 본문이다."}
    figs = {204: ["[표 1]\n" + table]}
    new = ("| 부화인 | 주화인을 보조하여 표시 |\n| :--- | :--- |\n| 중량표시 | 순중량과 총중량을 표기 |\n\n"
           "**15. 분할선적과 할부선적의 차이점**\n\n분할선적과 할부선적의 차이는 선적 일정이 잡혀 있느냐로 나뉜다.")
    out, rep = figure_enrich.splice(text, {204: new}, raw, figs)
    assert rep["done"] == [204]
    assert out.startswith("[p.203]\n앞 쪽 본문이 여기서 끝난다.\n\n[p.204]\n| 부화인 |")
    assert out.count("부화인") == 1 and out.count("중량표시") == 1
    assert out.count("## 15.분할선적과 할부선적의 차이점") == 1 and "##\n" not in out
    assert figure_enrich.splice(out, {204: new}, raw, figs)[0] == out
    # 앞 쪽 자기 표에 같은 줄이 있으면(표 머리 반복) 건드리지 않는다
    same = figure_enrich.splice(text, {204: new}, raw, {**figs, 203: figs[204]})[0]
    assert same.count("부화인") == 2


def test_next_page_heading_before_the_mark_stays_once_at_the_end():
    """실물(어려운무역실무 part2 451쪽): 다음 쪽 제목이 쪽 표지 앞(이 구간 끝)에 서 있다. 받은 글에 그 제목이
    없다고 쪽 맨 앞에 한 번 더 세우면 제목이 두 번 나오고 자리도 틀린다."""
    text = ("[p.451]\n수입신고필증 을지 품명 COCOA POWDER 수량 단가 금액 이하여백\n\n## 2.양수도 계약서\n\n"
            "[p.452]\n양수도 계약서 양도자 상호 사업자번호 주소 대표이사\n")
    raw = {451: "수입신고필증 을지 품명 COCOA POWDER 수량 단가 금액 이하여백",
           452: "2.양수도 계약서\n양수도 계약서 양도자 상호 사업자번호 주소 대표이사"}
    new = "| 수입신고필증 | 을지 |\n|---|---|\n| 품명 | COCOA POWDER |\n| 수량 단가 금액 | 이하여백 |"
    out, rep = figure_enrich.splice(text, {451: new}, raw)
    assert rep["done"] == [451] and out.count("## 2.양수도 계약서") == 1
    assert out.startswith("[p.451]\n| 수입신고필증 |") and "\n\n## 2.양수도 계약서\n\n[p.452]\n" in out


def test_splicing_twice_leaves_an_already_spliced_page_alone():
    """실물(보강을 두 번에 나눠 돌린 책): 쪽이 문장 중간에서 끝나면 받은 글 끝에 잘린 조각이 있다. 한 번 끼운 글에
    다시 끼울 때 그 조각을 또 붙이면 같은 글이 두 번 나온다 — 이미 끼운 쪽은 건드리지 않는다."""
    text = ("[p.82]\n품목 수량 단가 표의 옛 글이다\n\n지게차로 들어 올릴 수 있도록 파레트 작업을 하게 됩니다. 이렇게 물품을 파\n"
            "[p.83]\n레트에 올려 고정하는 작업을 말한다.\n")
    raw = {82: "품목 수량 단가 표의 옛 글이다 지게차로 들어 올릴 수 있도록 파레트 작업을 하게 됩니다. 이렇게 물품을 파",
           83: "레트에 올려 고정하는 작업을 말한다."}
    new = {82: "| 품목 | 수량 |\n|---|---|\n| 단가 | 표의 옛 글이다 |\n\n"
               "지게차로 들어 올릴 수 있도록 파레트 작업을 하게 됩니다. 이렇게 물품을 파"}
    once, rep = figure_enrich.splice(text, new, raw)
    twice, rep2 = figure_enrich.splice(once, new, raw)
    assert rep["done"] == rep2["done"] == [82] and twice == once
    assert once.count("파레트 작업을 하게 됩니다") == 1 and once.count("이렇게 물품을 파") == 1


def test_unended_chart_line_at_page_end_takes_gemini_text_once():
    """쪽 끝 도표 글자가 문장 끝 없이 다음 쪽 글과 한 줄로 이어져 있으면(OCR) 그 줄 전체가 '걸친 문장' 으로
    잡혀, 첫 번째에는 받은 글의 도표를 떼고 옛 줄을 남겼다가 두 번째에는 받은 글을 넣어 결과가 바뀌었다
    (실물: 매킨지 83·84쪽). 받은 글에서 그 몫이 여러 문단이면 잘린 문장이 아니다 — 받은 글을 그대로 쓴다."""
    text = ("[p.5]\n앞 문단이다.\n\n자료원 내부 설문조사 프로젝트 관리 능력 부족 달성률 백 팔십 육십 "
            "다음쪽 제목 줄 다음쪽 본문 글자들\n\n[p.6]\n남은 글\n")
    raw = {5: "앞 문단이다. 자료원 내부 설문조사 프로젝트 관리 능력 부족 달성률 백 팔십 육십",
           6: "다음쪽 제목 줄 다음쪽 본문 글자들 남은 글"}
    new = {5: "앞 문단이다.\n\n자료원 : 내부 설문조사\n\n**프로젝트 관리 능력 부족**\n\n달성률 백 팔십 육십",
           6: "다음쪽 제목 줄\n\n다음 쪽 본문 글자가 남은 글"}      # OCR 과 글자가 조금 달라 꼬리가 그대로 맞지 않는다
    once, rep = figure_enrich.splice(text, new, raw)
    assert rep["done"] == [5, 6]
    assert "자료원 : 내부 설문조사" in once and "자료원 내부 설문조사" not in once
    assert once.count("다음쪽 제목 줄") == 1
    assert figure_enrich.splice(once, new, raw)[0] == once


def test_sentence_cut_at_page_end_is_joined_not_split_into_paragraphs():
    """받은 글이 여러 문단이라 옛 줄을 남기지 않을 때, 받은 글이 문장 중간에서 끝나면 뒤 쪽 몫을 문단으로
    떼지 않고 잇는다(실물: part2 372쪽 '조사하⏎⏎는 회사가')."""
    text = ("[p.5]\n앞 문단이다.\n\n조사 결과 보고서 보험사고가 발생하여 클레임이 생기면 손해를 조사하는 회사가 되겠습니다.\n\n"
            "[p.6]\n일반적으로 둘은 같은 회사입니다.\n")
    raw = {5: "앞 문단이다. 조사 결과 보고서 보험사고가 발생하여 클레임이 생기면 손해를 조사하",
           6: "는 회사가 되겠습니다. 일반적으로 둘은 같은 회사입니다."}
    new = {5: "앞 문단이다.\n\n**조사 결과 보고서**\n\n보험사고가 발생하여 클레임이 생기면 손해를 조사하"}
    once, rep = figure_enrich.splice(text, new, raw)
    assert rep["done"] == [5]
    assert "손해를 조사하는 회사가 되겠습니다." in once and once.count("회사가 되겠습니다") == 1
    assert figure_enrich.splice(once, new, raw)[0] == once
    # 짧은 표제 줄(로고·'목록')에는 뒤 쪽 글을 붙이지 않는다
    short = {5: "앞 문단이다.\n\n**조사 결과 보고서**\n\n손해 목록"}
    assert "손해 목록\n\n" in figure_enrich.splice(text, short, raw)[0]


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
    assert out == ("앞 문단이다.\n\n[도식]\n```text\n┌──────┐\n│ 팀장 │\n└──┬───┘\n   ├──▶ [ 개발 ]\n   └──▶ [ 운영 ]\n```\n"
                   "(도식 원본: PDF 6쪽)\n\n뒤 문단이다.")
    assert figure_enrich.fence_diagrams(out) == out


def test_diagram_without_edges_boxes_only_itself():
    """[연결] 이 없는 도식은 첫 빈 줄까지만 — 뒤 본문과 다음 쪽 도식은 상자에 들어가지 않는다."""
    text = "[도식]\n가 → 나\n\n본문 문단이다.\n[p.7]\n[도식]\n다 → 라\n\n[연결]\n다 -> 라\n\n끝 문단이다."
    out = figure_enrich.fence_diagrams(text)
    assert "```text\n가 → 나\n```\n\n본문 문단이다.\n[p.7]" in out
    assert "│ 다   │" in out and out.endswith("```\n\n끝 문단이다.")
    assert figure_enrich.fence_diagrams("도식이 없는 글\n[연결] 이라는 말") == "도식이 없는 글\n[연결] 이라는 말"


def test_enriching_twice_with_a_diagram_changes_nothing(tmp_path, monkeypatch):
    answer = _G6.replace(_TABLE, _TABLE + "\n\n[도식]\n수출 → 수입\n\n[연결]\n수출 -> 수입")
    md, calls = _env(tmp_path, monkeypatch, [answer])
    agy_enrich.run_book(md, model="flash")
    first = md.read_text(encoding="utf-8")
    assert "│ 수출 │\n└──┬───┘\n   │\n   ▼\n┌──────┐\n│ 수입 │" in first and first.count("```") == 2
    assert first.count("(도식 원본: PDF 6쪽)") == 1 and "[연결]" not in first
    agy_enrich.run_book(md, model="flash")
    assert md.read_text(encoding="utf-8") == first and len(calls) == 1


def test_book_enriched_in_the_old_shape_is_redrawn_in_place(tmp_path, monkeypatch):
    """평문 도식으로 이미 끼운 책 — 보내지 않고 상자 그림으로 바뀌며, 앞뒤 쪽과 쪽 경계 글은 그대로다."""
    answer = _G6.replace(_TABLE, "[도식]\n" + "\n".join(f"단계{i} →" for i in range(9)) + "\n\n[연결]\n"
                         + "\n".join(f"단계{i} -> 단계{i + 1}" for i in range(8)))
    md, calls = _env(tmp_path, monkeypatch, [])
    figure_enrich._write_cache(md, {"6": {"md": answer}})
    raw, figs = {p.page_num: p.raw_text for p in _pages()}, {p.page_num: p.figures for p in _pages()}
    md.write_text(figure_enrich.splice(_MD, {6: answer}, raw, figs)[0], encoding="utf-8")
    agy_enrich.run_book(md)
    out = md.read_text(encoding="utf-8")
    assert calls == [] and out.count("│ 단계3 │") == 1 and "->" not in out
    assert out.count("넘어가서 끝난다") == 1 and out.count("마지막 문장은 일곱째") == 1 and out.endswith(f"\n[p.7]\n{_S7}\n")
    assert out.count("(도식 원본: PDF 6쪽)") == 1


def test_single_paragraph_page_glued_to_next_page_text_is_not_spliced_again():
    """쪽 글이 문단 하나이고 뒤 쪽 조각이 같은 줄에 붙은 쪽 — 돌릴 때마다 문단이 또 붙었다(실물: 판매의원리2 36쪽)."""
    para = "복잡한 사람들에게 복잡한 상품을 판매하기란 무척 어려운 일이다. " * 5 + "이와 같이 창의력은 가"
    text = f"머리\n\n# 판매의 원리\n\n[p.6]\n{para}경쟁시장에서 어려운 일이기도하다.\n[p.7]\n사람들이 설득당한다.\n"
    raw = {6: para, 7: "경쟁시장에서 어려운 일이기도하다. 사람들이 설득당한다."}
    new = {6: f"6장\n\n# 판매의 원리 1:\n# 구매촉진요소와 시장조사\n\n{para}"}
    assert figure_enrich.splice(text, new, raw)[0] == text
    # 표가 있는 쪽은 본문이 이미 같아도 표를 끼워야 한다
    table = {6: new[6] + "\n\n| 구분 | 값 |\n| --- | --- |\n| 원가 | 100 |\n| 이익 | 200 |"}
    assert "| 원가 | 100 |" in figure_enrich.splice(text, table, raw)[0]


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
