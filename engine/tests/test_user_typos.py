"""사용자 오타 사전 — 의심 목록에서 사람이 확인해 등록한 항목만 글자를 바꾼다(intent 2026-10-17)."""
import pytest

from core import spacing, user_typos


def test_registered_pairs_are_applied(tmp_path):
    p = tmp_path / "user_typos.tsv"
    added, rejected = user_typos.add([("흘륨한", "훌륭한"), ("넉녁한", "넉넉한")], p)
    assert added == 2 and rejected == []
    out, n = user_typos.apply("참 흘륨한 사람이다. 넉녁한 마음과 흘륨한 뜻", p)
    assert out == "참 훌륭한 사람이다. 넉넉한 마음과 훌륭한 뜻"
    assert n == 3


def test_apply_twice_gives_same_result(tmp_path):
    p = tmp_path / "user_typos.tsv"
    user_typos.add([("걷모습", "겉모습")], p)
    once, _ = user_typos.apply("걷모습만 보고", p)
    assert user_typos.apply(once, p) == (once, 0)


def test_rejects_unsafe_pairs(tmp_path):
    p = tmp_path / "user_typos.tsv"
    user_typos.add([("걷모습", "겉모습")], p)
    added, rejected = user_typos.add([
        ("이", "의"),            # 1자 — 다른 낱말 속에서 바뀐다
        ("같다", "같다"),        # 바뀌는 것 없음
        ("공부", "공부를"),      # 고칠 말이 틀린 말을 품음 → 돌릴 때마다 다시 바뀜
        ("겉모", "곁모"),        # 기존 고칠 말('겉모습') 속에 들어 있음 → 연쇄
        ("", "빈칸"),
    ], p)
    assert added == 0
    assert len(rejected) == 5
    assert user_typos.load(p) == {"걷모습": "겉모습"}


def test_longest_match_wins_and_no_chaining(tmp_path):
    p = tmp_path / "user_typos.tsv"
    user_typos.add([("지해", "지혜"), ("지해를", "지혜를")], p)
    assert user_typos.apply("지해를 얻고 지해로", p) == ("지혜를 얻고 지혜로", 2)


def test_count_and_missing_file(tmp_path):
    p = tmp_path / "없음.tsv"
    assert user_typos.load(p) == {}
    assert user_typos.apply("그대로", p) == ("그대로", 0)
    assert user_typos.count("흘륨 흘륨 훌륭", "흘륨") == 2


def test_real_dictionary_keeps_normal_words():
    """실제 사전(engine/user_typos.tsv)이 정상 낱말 속 부분 일치로 글을 망가뜨리지 않는지.
    2026-11-14·15 판독 원문 131권 실측으로 지우거나 좁힌 항목의 피해 사례다 — 같은 꼴을 다시 등록하면 걸린다."""
    keep = [
        "유지해야 한다", "의지해 걷는다", "마키아벨리의 군주론",          # 지해→지혜, 벨리→밸리
        "기존제품과 기존제도", "햇빛을 받으며 빛이 났다", "오롯이 남았다",
        "헤로도토스의 역사", "환난 속에서", "몸에 배게 한다", "남에게 속지 마라",
        "영원이라고 보아도", "이런 전언은", "사람들과 교유하라", "페기는 말했다",
        "공부체력과 심부체온", "계단게임", "역전게임", "야구메이저리그", "손사래를 쳤다",
        "브래트랜드에게", "그대신리더들은", "까지헤아려", "현제품의 취약점",
        # 2026-12-05 일괄 등록 973개에서 훼손된 낱말(문맥 검사 + 사전 정리)
        "필요한 에너지를 얻는다", "좋은 아이디어가 떠올랐다", "그는 여전히 웃었다", "정말 궁금했다",
        "심장에 무리가 간다", "의자에 앉았다", "결단력이 필요하다", "비행기가 날아갔다", "몸은 젊어 보였다",
        "궁극적인 목표", "아이에게 말했다", "부지런히 일했다", "밝은 빛을 향해", "예정된 일정",
        "나는 그린 스트리트에 살았다",
    ]
    words = user_typos.load()
    for s in keep:
        assert user_typos.apply(s) == (s, 0), s
        # 문맥 검사에 기대지 않고 사전 자체에도 이 낱말들의 조각이 없어야 한다
        assert not [w for w in words if w in s], s


@pytest.mark.skipif(not spacing.is_available(), reason="kiwipiepy 미설치")
def test_context_guard_blocks_partial_match_in_normal_word(tmp_path):
    """잘못 등록한 항목이 정상 낱말 속에서 맞아도 문맥 점수가 나빠지면 바꾸지 않는다(2026-12-05 실측 피해 사례)."""
    p = tmp_path / "user_typos.tsv"
    user_typos.add([("지를", "쥐를"), ("이디", "어디"), ("전히", "전이"), ("장에", "장애"),
                    ("날아", "나라"), ("젊어", "짊어"), ("호홉", "호흡"), ("홍분", "흥분")], p)
    keep = "필요한 에너지를 얻는다. 좋은 아이디어는 여전히 심장에 남는다. 새가 날아 갔다. 몸은 젊어 보였다."
    assert user_typos.apply(keep, p) == (keep, 0)
    fixed, n = user_typos.apply("명상과 복식호홉 등을 한다. 쉽게 홍분해서 탈이다.", p)
    assert fixed == "명상과 복식호흡 등을 한다. 쉽게 흥분해서 탈이다." and n == 2


@pytest.mark.skipif(not spacing.is_available(), reason="kiwipiepy 미설치")
def test_register_rejects_fragment_of_normal_words(tmp_path):
    """책 본문을 주면, 그 책에서 고쳐지는 자리가 드문 항목(정상 낱말 조각)은 등록을 거부한다."""
    p = tmp_path / "user_typos.tsv"
    book = "필요한 에너지를 얻는다. 메시지를 보냈다. 의지를 다졌다. 명상과 복식호홉 등을 한다."
    added, rejected = user_typos.add([("지를", "쥐를"), ("호홉", "호흡")], p, text=book)
    assert added == 1 and user_typos.load(p) == {"호홉": "호흡"}
    assert rejected[0][0] == "지를" and "곳만" in rejected[0][2]


def test_removed_pairs_are_not_registered_again(tmp_path, monkeypatch):
    """정리에서 뺀 쌍(user_typos_removed.tsv)은 백업 합치기·재등록으로 되살아나지 않는다."""
    monkeypatch.setattr(user_typos, "PATH", tmp_path / "user_typos.tsv")
    monkeypatch.setattr(user_typos, "REMOVED_PATH", tmp_path / "user_typos_removed.tsv")
    user_typos.REMOVED_PATH.write_text("발건\t발권\n", encoding="utf-8")
    added, rejected = user_typos.add([("발건", "발권"), ("호홉", "호흡")], user_typos.PATH)
    assert added == 1 and rejected[0][:2] == ("발건", "발권")
    assert user_typos.add([("발건", "발견")], user_typos.PATH)[0] == 1   # 바른 고칠 말은 받는다


def test_real_removed_list_does_not_overlap_dictionary():
    words, removed = user_typos.load(), user_typos.load(user_typos.REMOVED_PATH)
    assert not [w for w, r in removed.items() if words.get(w) == r]


def test_file_is_plain_tsv(tmp_path):
    p = tmp_path / "user_typos.tsv"
    user_typos.add([("바껄", "바꿀")], p)
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    assert lines == ["바껄\t바꿀"]
