"""Single-writer app controller. One setting transaction per accepted action."""
from ..answer_input import course_non_typing
from ..app_clock import utc_now
from ..spelling_input import default_mode
from ..verb_drill import session
from . import practice as p
from .bank import index_cards
from .catalog import Catalog
from .grading import grade


class DrillHost:
    """Own the active drill slot and its profile across practice and review pages."""

    def __init__(self, app):
        self.app = app
        self._owner = app.store

    def practice(self, cards, *, pending=None):
        return Practice(self._owner, cards, pending=pending)

    def mount(self, view):
        previous = getattr(self.app, "_verb_drill", None)
        self.app._verb_drill = view
        return previous

    def attached(self, view):
        return self.app.store is self._owner and self.app._verb_drill is view

    def no_text(self):
        return course_non_typing(self._owner)

    def settings(self):
        from ..arrangement.model import Orientation
        from ..arrangement.services.preferences import ArrangementPreferences

        return p.Options(no_text=self.no_text(),
                         breadth=ArrangementPreferences(self._owner).orientation() is Orientation.BREADTH)


class Practice:
    def __init__(self, store, cards, *, clock=utc_now, pending=None):
        self.store = store
        self.aliases = dict(cards.draft_aliases) if isinstance(cards, Catalog) else {}
        self.index = index_cards(cards.cards if isinstance(cards, Catalog) else cards)
        self.mainline = cards.mainline if isinstance(cards, Catalog) else None
        if self.mainline and self.mainline.store is not store:
            raise ValueError("片假名题库与当前学习档不匹配")
        self.courses = frozenset(c.entry.course_id for c in self.index.values())
        self.clock = clock
        self.shown_examples = set()
        self._prior = None
        self._guarded = set()
        self._excluded_full_form_courses = pending if pending is not None else set()

    def protect(self, courses):
        """Only full disclosures survive re-entry. Never transfer the shown-example list."""
        self._excluded_full_form_courses.update(courses)

    def _finished(self, r):
        if (not r or r["pos"] != len(r["keys"]) or not any(v != "skip" for v in r["results"])
                or any(k not in self.index for k in r["keys"])):
            return None
        return {self.index[k].entry.course_id for k in r["keys"]}

    def isolated(self, courses):
        """No reconstruction from recent scores. Require a known previous and current round."""
        if not courses:
            return True
        r = self.load()["round"]
        current = self._finished(r)
        return bool(current and self._prior and self._prior[0] == r["id"]
                    and self._prior[1] and courses.isdisjoint(self._prior[1] | current))

    def load(self):
        state = self.store.get_setting(p.KEY, p.empty())
        p.validate(state)
        r = state["round"]
        if r and self.aliases and r["pos"] == len(r["results"]) < len(r["keys"]):
            # Editing this answer must not commit a mapping for any later slot.
            # Resolve that slot only when reached, under its then-current directory.
            pos = r["pos"]
            mapped = self.aliases.get(r["keys"][pos])
            if (mapped and mapped not in r["keys"]
                    and all(self.aliases.get(k) != mapped for k in r["keys"][pos + 1:])):
                keys = list(r["keys"])
                keys[pos] = mapped
                state = dict(state, round=dict(r, keys=keys))
        return state

    def observations(self):
        """Recent evidence for the read-only scheduler adapter, never a list of due cards."""
        paused = self._paused(self.clock())
        return p.observations(self.load(), self.index, paused)

    def _paused(self, now, cid=None):
        if self.mainline:
            return self.mainline.paused((cid,) if cid else self.courses, now)
        return self.store.library_unavailable_ids()

    def blocked(self, card):
        cid = card.entry.course_id
        return cid in self._paused(self.clock(), cid)

    def guide_available(self, guide):
        if not self.mainline:
            return True
        needed = {"".join(guide.beats), guide.transfer}
        pairs = {(c.entry.course_id, c.entry.reading) for c in self.index.values()
                 if c.entry.reading in needed}
        paused = self.mainline.paused({cid for cid, _ in pairs}, self.clock())
        return needed <= {reading for cid, reading in pairs if cid not in paused}

    def _save(self, state):
        p.validate(state)
        self.store.set_setting(p.KEY, state)

    def _day(self):
        return self.store.study_day(self.clock()).toordinal()

    def plan(self, options, *, exclude=None):
        now = self.clock()
        day = self.store.study_day(now).toordinal()

        paused = self._paused(now).union(self.shown_examples, self._guarded, self._excluded_full_form_courses)
        if exclude:
            paused = paused.union(exclude)
        return p.select(self.load(), self.index, options, day, paused=paused)

    def begin(self, options, *, replace=False, exclude=None):
        state = self.load()
        r = state["round"]
        if r and r["pos"] < len(r["keys"]) and not replace:
            raise ValueError("还有未结束的练习，可继续或重新开始")
        cards = self.plan(options, exclude=exclude)
        started = p.start(state, cards, options, default_mode(self.store))
        self._save(started)
        self._prior = (started["round"]["id"], self._finished(r))
        # Replacing or skipping a whole intervening round must not undo a full-form exclusion.
        self._guarded.update(c.entry.course_id for c in self.index.values()
                             if c.restore == "full" and c.entry.course_id in self.shown_examples)
        self.shown_examples.clear()

    def current(self):
        state = self.load()
        active = p.current(state, self.index)
        if not active:
            return None
        card, token, method = active
        r = state["round"]
        answered = len(r["results"]) > r["pos"]
        if self.blocked(card):
            return {"token": token, "paused": True, "answered": answered}
        if card.listening and not r["heard"]:
            return dict(token=token, pos=r["pos"], count=len(r["keys"]), prompt=card.prompt,
                        answered=False, listen=True)
        view = dict(token=token, pos=r["pos"], count=len(r["keys"]), method=method,
                    draft=r["draft"], answered=answered, **card.front())
        if answered:
            result = grade(card, r["entered"], reveal=r["results"][-1] == "unknown")
            view.update(card.solution(), message=result.message, result=result.result, errors=result.errors,
                        entered=r["entered"])
        return view

    def played(self, token):
        """Only called after a successful playback of the currently visible task."""
        state = self.load()
        active = p.current(state, self.index)
        r = state["round"]
        if (not active or active[1] != token or not active[0].listening
                or len(r["results"]) != r["pos"]
                or self.blocked(active[0])):
            return False
        self._save({**state, "round": dict(r, heard=True, replays=r["replays"] + 1)})
        return True

    def draft(self, token, value, method, *, hint=False):
        state = self.load()
        edited = p.edit(state, self.index, token, value, method, hint=hint)
        if edited != state:
            if self.mainline and self.blocked(p.current(state, self.index)[0]):
                return
            self._save(edited)

    def _save_step(self, state):
        self._save(state)
        finished = self._finished(state["round"])
        if finished and finished.isdisjoint(self._excluded_full_form_courses):
            self._guarded.clear()
            self._excluded_full_form_courses.clear()

    def answer(self, token, value="", *, reveal=False, skip=False):
        state = self.load()
        active = p.current(state, self.index)
        if not active or token != active[1]:
            return None
        if not skip and self.blocked(active[0]):
            raise ValueError("这项练习已暂停，请跳过")
        new, event = p.submit(state, self.index, token, value, self._day(), reveal=reveal, skip=skip)
        if new is not state:
            self._save_step(new)
        return event

    def advance(self, token):
        state = self.load()
        active = p.current(state, self.index)
        if active and token == active[1]:
            new = session.advance(state)
            if new is not state:
                self._save_step(new)
