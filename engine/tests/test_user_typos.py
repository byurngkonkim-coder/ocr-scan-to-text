"""사용자 오타 사전 — 의심 목록에서 사람이 확인해 등록한 항목만 글자를 바꾼다(intent 2026-10-17)."""
from core import user_typos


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
    ]
    for s in keep:
        assert user_typos.apply(s) == (s, 0), s


def test_file_is_plain_tsv(tmp_path):
    p = tmp_path / "user_typos.tsv"
    user_typos.add([("바껄", "바꿀")], p)
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    assert lines == ["바껄\t바꿀"]
