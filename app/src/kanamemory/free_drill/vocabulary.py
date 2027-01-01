"""Reviewed additions. Keep optional vocabulary separate from mandatory instruction."""
from ..verb_drill.forms import Verb

_GROUPS = {
    "godan": """
受け取る/うけとる 思い出す/おもいだす 見つかる/みつかる 覆う/おおう 放る/ほうる
吸い込む/すいこむ 支払う/しはらう 持ち込む/もちこむ 盗む/ぬすむ 呼び出す/よびだす
見舞う/みまう 見送る/みおくる 詰まる/つまる 膨らむ/ふくらむ 写る/うつる
見直す/みなおす 振り返る/ふりかえる 引き出す/ひきだす 頑張る/がんばる 繰り返す/くりかえす
間に合う/まにあう 飛び出す/とびだす 追いつく/おいつく 出会う/であう 引っ張る/ひっぱる
引きずる/ひきずる 旅立つ/たびだつ 近づく/ちかづく 引っ越す/ひっこす 吹き出す/ふきだす
取り戻す/とりもどす 知り合う/しりあう 助かる/たすかる 捕まる/つかまる 疑う/うたがう 抜け出す/ぬけだす
""",
    "ichidan": """
収める/おさめる 漬ける/つける 慌てる/あわてる 崩れる/くずれる 務める/つとめる
越える/こえる 引き上げる/ひきあげる 押さえる/おさえる 受け止める/うけとめる
""",
}
EXTRA = frozenset(Verb(*entry.split("/"), kind) for kind, entries in _GROUPS.items()
                  for entry in entries.split())
INTENTIONAL = frozenset("""
受け取る 支払う 持ち込む 呼び出す 見舞う 見送る 見直す 振り返る 引き出す 頑張る
繰り返す 追いつく 引っ張る 旅立つ 近づく 引っ越す 取り戻す 収める 漬ける
務める 越える 引き上げる 押さえる 受け止める 抜け出す
""".split())


def allowed(v, target):
    if v not in EXTRA:
        return True
    if target == "vol":
        return v.word in INTENTIONAL
    return target in ("base", "masu", "masen", "mashita", "masendeshita", "nai", "nakatta", "te", "ta", "ba")
