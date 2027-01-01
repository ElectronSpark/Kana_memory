"""New word lessons remain opt-in and are bound to their reviewed dictionary readings."""
from kanamemory.auxiliary_drill import bank as aux
from kanamemory.predicate_drill import bank as pred, forms
from kanamemory.verb_drill import bank as verb, lexicon

VERBS = {
    "滑る": ("すべる", "te", "すべって"), "蹴る": ("ける", "te", "けって"),
    "焦る": ("あせる", "ta", "あせった"), "目立つ": ("めだつ", "te", "めだって"),
    "転ぶ": ("ころぶ", "te", "ころんで"), "防ぐ": ("ふせぐ", "ta", "ふせいだ"),
    "飽きる": ("あきる", "te", "あきて"), "着せる": ("きせる", "te", "きせて"),
    "欠席": ("けっせき", "ta", "けっせきした"), "到着": ("とうちゃく", "te", "とうちゃくして"),
}
TERMS = {
    "苦い": ("にがい", "neg", "にがくない"), "酸っぱい": ("すっぱい", "past", "すっぱかった"),
    "汚い": ("きたない", "neg", "きたなくない"), "つまらない": ("つまらない", "past", "つまらなかった"),
    "悲しい": ("かなしい", "join", "かなしくて"), "幼い": ("おさない", "past", "おさなかった"),
    "丁寧": ("ていねい", "before", "ていねいな"), "親切": ("しんせつ", "past_neg", "しんせつではなかった"),
    "曖昧": ("あいまい", "past", "あいまいだった"), "にぎやか": ("にぎやか", "join", "にぎやかで"),
    "大学生": ("だいがくせい", "naru", "だいがくせいになる"), "会社員": ("かいしゃいん", "past", "かいしゃいんだった"),
    "看護師": ("かんごし", "naru", "かんごしになる"), "警察官": ("けいさつかん", "nara", "けいさつかんなら"),
}


def lessons(table):
    return [dict(title=k, reading=v[0], instruction_status="ready") for k, v in table.items()]


def test_admission_requires_title_reading_and_ready_lesson():
    for rows, bind in ((lessons(VERBS), lexicon.bind), (lessons(TERMS), forms.bind)):
        assert len(list(bind(rows))) == len(rows)
        for change in (dict(reading="？"), dict(instruction_status="draft"), dict(dictionary_only=True)):
            assert not list(bind([dict(r, **change) for r in rows]))


def test_generated_verbs_keep_the_correct_stem_and_class():
    bank = verb.Bank(lexicon.bind(lessons(VERBS)))
    opts = verb.Options(blank="whole", hints=True, targets=("te", "ta", "potential", "vol"))
    cards = {(c.verb.word.removesuffix("する"), c.target): c for c in bank.cards(opts)}
    for word, (_, target, answer) in VERBS.items():
        assert cards[word, target].grade(answer) == "correct"
    assert cards["蹴る", "te"].grade("けて") != "correct"
    assert cards["着せる", "te"].grade("きさせて") != "correct"
    assert ("転ぶ", "vol") not in cards


def test_predicate_forms_do_not_guess_class_from_final_kana():
    bank = pred.Bank(forms.bind(lessons(TERMS)))
    opts = pred.Options(groups=tuple(forms.GROUPS), targets=tuple(dict.fromkeys(v[1] for v in TERMS.values())))
    cards = {(c.verb.word, c.target): c for c in bank.cards(opts)}
    for word, (_, target, answer) in TERMS.items():
        assert cards[word, target].grade(answer) == "correct"
    assert cards["にぎやか", "join"].grade("賑やかで") == "correct"
    assert cards["丁寧", "before"].grade("ていねい") == "wrong"
    assert cards["親切", "before"].hint == forms.GROUPS["na"]


def test_auxiliary_drill_stays_within_installed_senses():
    items = (*lexicon.bind(lessons(VERBS)), *forms.bind(lessons(TERMS)))
    for direction in ("split", "build"):
        opts = aux.Options(direction=direction, medium="mixed")
        assert not list(aux.Bank(()).cards(opts))
        offered = list(aux.Bank(items).cards(opts))
        assert {c.item for c in offered} == set(items)
        assert all(c.grade(c.answer) == "correct" for c in offered)
        assert not any(c.item.word == "滑る" and c.target in {"want", "voice", "layers"} for c in offered)
        if direction == "split":
            roots = {item.word for item in items}
            assert all(len(set(c.roots()) & roots) >= 3 for c in offered)
            assert {c.roots().index(c.item.word) for c in offered} == {0, 1, 2}
