"""Shared word transformation screen. Rules and allowed interpretations belong to each drill."""
from difflib import SequenceMatcher

from .. import ui_components as u
from ..answer_feedback import build_answer_feedback
from ..spelling_display import build_spelling_comparison
from . import paired, runtime
from .forms import KANJI, normalize
from .ui import Drill, button, pinned, word


class TransformDrill(Drill):
    @property
    def settings_key(self):
        return self.module.KEY

    play_label = "播放词形"

    def __init__(self, app, mode):
        bank = self.module
        state = runtime.load_setting(app, bank.KEY, bank.empty(), bank.validate)
        super().__init__(app, state, mode, bank=bank.installed_bank(), option_type=bank.Options)

    def records(self):
        opts = self.module.Options
        stats = paired.totals(self.state["counts"], opts)
        controls = self.examples()
        controls.append(u.label("独立答对 / 作答 · 跳过和改看文字不计入", bold=True))
        for topic, name in opts.topics.items():
            labels = []
            for key, label in opts(topic=topic).available_directions.items():
                if key != "mixed":
                    correct, total = stats[topic, key]
                    labels.append(f"{opts.directions[key]} {correct}/{total}")
            controls.append(u.label("　".join([name, *labels])))
        self.screen("verb_options", *controls, pinned(button("返回", self.setup)), title=self.records_title)

    def explanation(self, card, chosen):
        path = card.steps(chosen)
        result = path[-1]
        yield word(self.app, result.written, result.kana)
        yield u.label(" → ".join(f.written for f in path), size=18, text_role="study")
        yield from self.notes(chosen)

    def result(self, card, identity, subtitle):
        r = self.state["round"]
        outcome, entered = r["results"][-1], r["entered"]
        signal = {"correct": "correct", "unknown": "revealed"}.get(outcome, "incorrect")
        body = [build_answer_feedback({"outcome": signal, "revealed": signal == "revealed"},
                                      distinguish_reveal=True)]
        chosen = card.match(entered) if outcome == "correct" else None
        chosen = chosen or card.solutions[0]
        if outcome == "wrong":
            text = normalize(entered)[:100]
            options = ((s, p) for p in card.solutions for s in card.spellings(p))
            expected, chosen = max(options, key=lambda x: (
                bool(KANJI.search(text)) == bool(KANJI.search(x[0])),
                SequenceMatcher(None, text, x[0]).ratio()))
            body.append(build_spelling_comparison(self.app, expected, entered, size=21))
        result = card.steps(chosen)[-1]
        body.extend(self.explanation(card, chosen))
        others = {card.steps(p)[-1].written for p in card.solutions} - {result.written}
        if others:
            body.append(u.label("也可用　" + "／".join(sorted(others)), text_role="study"))
        actions = [button("听答案", lambda: self.app.speak_text(result.kana))]
        if card.audio_prompt:
            actions.insert(0, button("听原题", lambda: self.app.speak_text(card.audio_prompt)))
        body.append(u.row(*actions))
        last = r["pos"] + 1 == len(r["keys"])
        body.append(pinned(button("查看结果" if last else "下一题", self.next_card, primary=True)))
        self.screen("verb_result", *body, identity=identity, subtitle=subtitle)
