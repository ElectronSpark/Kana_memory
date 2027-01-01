"""Describe the operation on the presented form. Never derive a cue from a solution."""
from .forms import GROUPS, Verb

# A label such as だろう can be the entire missing ending. Use the same
# description across each affected exercise, regardless of the particular answer.
_PREDICATE_BLANK = {
    "nara": "前提条件", "temo": "肯定让步", "darou": "普通推量", "deshou": "礼貌推量",
    "sugiru": "程度过高", "look": "样态", "report": "传闻", "rashii": "推断·据迹象",
    "kamo": "可能", "formal": "书面肯定",
}
_VERB_CHANGE = {
    "nai": "普通否定", "nakatta": "普通过去否定", "mashita": "礼貌过去",
    "masendeshita": "礼貌过去否定",
}


def visible_category(card):
    """Use the same category visibility for the prompt, counts and mastery."""
    c = getattr(card, "card", card)
    hint = getattr(c, "hint", "")
    return bool(hint) and hint not in GROUPS.values() and not isinstance(getattr(c, "item", None), Verb)


def _request(c):
    source, target, label = c.source, c.target, c.label.replace(" · ", "·")
    if source == "restore":
        # Honorifics require the family as well as the destination register.
        family, _, goal = label.rpartition(" → ")
        if goal == "普通体":
            return family + "·普通体"
        if goal == "还原辞书形":
            # E.g. 信じます accepts two bases here, but only one in the regular bank.
            return "辞书·任一" if c.shared else "辞书"
        return {"还原词条": "词条", "动词原形": "辞书",
                "い形容词": "い类", "な形词干": "な类词干", "还原前项·假名": "前项假名",
                "还原后项·假名": "后项假名"}.get(goal, goal)
    if source == "split":
        return "原词＋变化"
    if source == "build":
        return label.replace(" ＋ ", "＋").replace("（だろう系）", "").replace("（たい）", "")
    if source == "expand":
        return "还原完整说法" if label == "还原完整形" else label
    if source == "derive":
        return label.rpartition("·")[-1].replace("连用形名词", "连用名词")
    if source == "convert":
        if target == "stem":
            return "连用·ます前"
        if target in {"mashou", "nakereba", "tara", "tari", "naide", "nakute"}:
            return label.rpartition("·")[-1]
        return label.removesuffix("形")
    if source in {"quantity", "read", "shorten"} or hasattr(c, "side"):
        return label

    blank = getattr(c, "blank", "whole")
    if isinstance(getattr(c, "item", None), Verb):
        # Keep the bank's neutral ある negatives. No conjugation group or source hint.
        if blank == "change" and target in _VERB_CHANGE:
            return _VERB_CHANGE[target]
        return "ば" if target == "ba" else label.removesuffix("形")

    label = {"join": "肯定连接·て", "join_neg": "否定连接·て", "ba": "条件·ば"}.get(target, label)
    if blank != "whole":
        label = _PREDICATE_BLANK.get(target, label)
    return label.removesuffix("形")


def target_label(card):
    """The request only. The UI supplies the visible source and the single arrow."""
    c = getattr(card, "card", card)
    label = _request(c)
    # A noun and a な-adjective can have the very same prompt. In a partial
    # blank even the kana in a class name may be the missing connector.
    if visible_category(c):
        roles = ("い类", "な类") if getattr(c, "blank", "whole") == "whole" else ("一类", "二类")
        role = {"い形容词": roles[0], "な形容词": roles[1]}.get(c.hint, c.hint)
        return label + "·" + role
    return label
