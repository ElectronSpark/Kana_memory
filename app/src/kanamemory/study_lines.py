"""The route's lessons as two lines, words and grammar: the first part of the two-line design (pure).

The route stays one mixed order with its units, sections and ids; this module
only reads it as two projections. line_of puts a lesson on a line: words,
reading rules and common expressions on the word line, every other grammar
lesson on the grammar line, kana on neither. A section is a grammar section when
its lessons are all of the grammar line, else a word section (a section without
lessons, kana or references only, is on neither). Each line's next section is the
first section in route order on that line that is not optional and still has
new content (next_sections). suggest marks the line to add first, and verdict
says whether a section's lessons have enough gated questions with what is known
(learned, added and ticked): a hint, nothing is blocked. route_lines puts them
together for one overview (StudyPathService.overview()); while the route's next
section is on neither line (the kana stage) the lines wait behind it and the
suggestion is that section, as today. The second part (design 12 LS8):
when both lines are open the suggestion may follow the line behind its share
of the new-content time, which the caller measures (arrangement rules/lines)
and passes as ``behind``. No setting and nothing stored: every fact is derived
from the overview, the readiness table it is given
(route_mix.readiness.Readiness) and ``behind``.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass

from .route_mix.readiness import is_choice_key

WORD, GRAMMAR = "word", "grammar"
LINES = (WORD, GRAMMAR)
LINE_TITLES = {WORD: "词汇", GRAMMAR: "语法"}
PROGRESS_LINE_ORDER = (GRAMMAR, WORD)
PROGRESS_LINE_TITLES = {GRAMMAR: "语法", WORD: "词汇表达"}
# Grammar-family domains practised like words (whole-chunk recall): they stay on the word line.
WORD_LINE_DOMAINS = frozenset({"pronunciation", "expression"})
# The floor of the main-route mix (design 11 section 16, M5): a lesson is short of questions for an ability
# while fewer than min(that ability's templates, READY_FLOOR) can be asked.
READY_FLOOR = 3
ABILITY_ORDER = ("understanding", "application", "reading", "use", "listening")
ABILITY_SHORT = {"understanding": "理解", "application": "应用", "reading": "读法", "use": "使用", "listening": "听辨"}
# The mark and the reason of the suggestion (decision: one sentence, only when it changes the line).
SUGGEST_MARK = "建议先加"
NOT_READY_REASON = "「{grammar}」的题还要用到 {count} 项没加入的内容，先加「{words}」。"
# A section's display name where its title alone does not tell it apart (section_name).
NAME_ONE_LESSON = "{title}（{lesson}）"
NAME_LESSONS = "{title}（{lesson} 等 {count} 课）"
_UNLEARNED = frozenset({"added", "started"})


@dataclass(frozen=True, slots=True)
class OptionalWord:
    entry_id: str
    title: str
    more_questions: int
    more_applications: int = 0
    actions: tuple[tuple[str, int], ...] = ()

    @classmethod
    def from_gains(cls, entry_id, title, gains):
        """Count each new stimulus once, even when it has a listening twin."""
        counts = {}
        for row in gains.values():
            mode = row["input_mode"]
            if row["kind"] == "grammar_audio_meaning":
                action = "听句选义"
            elif mode == "choice":
                action = "选义" if row["kind"] == "grammar_meaning" else "点选"
            else:
                action = {"reorder": "重排", "multi_cloze": "选词填空", "text": "键入",
                          "typing": "键入", "free_text": "键入"}.get(mode, "其他")
            counts[action] = counts.get(action, 0) + 1
        meaning = sum(ability == "understanding" for ability, _ in gains)
        return cls(entry_id, title, meaning, len(gains) - meaning, tuple(counts.items()))

    @property
    def action_label(self) -> str:
        if not self.actions:
            return ""
        return "学会后预计多练" + "、".join(f"{name} {n} 题" for name, n in self.actions)

    @property
    def label(self) -> str:
        gains = []
        if self.more_questions:
            gains.append(f"{self.more_questions} 道理解题")
        if self.more_applications:
            gains.append(f"{self.more_applications} 道应用题")
        return f"选补 {self.title}（多 {'、'.join(gains)}）"


@dataclass(frozen=True, slots=True)
class BackgroundAnswers:
    words: int
    meaning: int
    reading: int
    both: int

    @classmethod
    def for_words(cls, words, answers):
        if not words:
            return None
        meaning = {cid for cid in words if "understanding" in answers.get(cid, ())}
        reading = {cid for cid in words if "reading" in answers.get(cid, ())}
        return cls(len(words), len(meaning), len(reading), len(meaning & reading))

    @property
    def label(self) -> str:
        if not self.meaning and not self.reading:
            return f"涉及 {self.words} 个背景词。最近一次正式作答中，词义和读音都缺少独立答对的记录。"
        return (f"涉及 {self.words} 个背景词。按各项最近一次正式作答统计，独立答对词义 {self.meaning} 个、"
                f"读音 {self.reading} 个，两项都答对 {self.both} 个。")


@dataclass(frozen=True, slots=True)
class BackgroundReview:
    title: str
    questions: int
    missing: tuple[str, ...]
    recall: tuple[tuple[str, str], ...] = ()

    @property
    def label(self) -> str:
        return f"{self.title} · 可复习{'和'.join(self.missing)} · 涉及 {self.questions} 题"


@dataclass(frozen=True, slots=True)
class Recommendation:
    entry_id: str
    title: str
    ready_questions: int
    prerequisites: tuple[str, ...]
    optional_words: tuple[OptionalWord, ...]
    application_questions: int | None = None
    non_typing_applications: int | None = None
    background: BackgroundAnswers | None = None
    review_words: tuple[BackgroundReview, ...] = ()
    pending_words: tuple[OptionalWord, ...] = ()

    @property
    def summary(self) -> str:
        info = f"语法优先 · {self.title}（{self.ready_questions} 道可用理解题）"
        if self.application_questions == 0:
            info += "。可先练理解，当前没有能直接练的应用题"
        elif self.application_questions:
            info += f"。另有 {self.application_questions} 道应用题"
            if self.non_typing_applications == 0:
                info += "，都需键入"
            elif self.non_typing_applications == self.application_questions:
                info += "，都无需键入"
            elif self.non_typing_applications:
                info += f"，其中 {self.non_typing_applications} 道无需键入"
        if self.prerequisites:
            info += "。必要前置已满足 · " + "、".join(self.prerequisites)
        return info


def line_of(family, domain) -> str | None:
    """WORD, GRAMMAR, or None (kana and anything that is not a lesson)."""
    if family == "word":
        return WORD
    if family == "grammar":
        return WORD if domain in WORD_LINE_DOMAINS else GRAMMAR
    return None


def entry_line(entry: Mapping) -> str | None:
    """The line of one overview entry: only a lesson (kind "learning") has one."""
    if entry.get("kind") != "learning":
        return None
    return line_of(entry.get("family"), entry.get("domain"))


def section_line(section: Mapping) -> str | None:
    """GRAMMAR when every lesson of the section is of the grammar line, WORD when some lesson is not,
    None without lessons."""
    lines = {entry_line(entry) for entry in section.get("entries", ()) if entry.get("kind") == "learning"}
    if not lines:
        return None
    return GRAMMAR if lines == {GRAMMAR} else WORD


def route_sections(overview: Mapping) -> Iterator[Mapping]:
    """Every section of an overview (or a route tree), in route order."""
    for stage in overview.get("stages", ()):
        for unit in stage.get("units", ()):
            yield from unit.get("sections", ())


def open_section(section: Mapping) -> bool:
    """A section the next-section rule may name: not optional and with new content."""
    return bool(section.get("new_count")) and not section.get("optional")


def next_sections(overview: Mapping, count: int, line: str | None = None) -> list:
    """The next ``count`` sections in route order (``line`` None: today's rule over the whole route), else
    the next ``count`` sections of that line."""
    result = []
    for section in route_sections(overview):
        if open_section(section) and (line is None or section_line(section) == line):
            result.append(section)
            if len(result) >= count:
                break
    return result


def section_name(section: Mapping, shared: Collection[str]) -> str:
    """The name a page gives a section it offers to add: its title alone when no other section of the route
    tree has that title (``shared``: the titles several sections have); otherwise the title with its first
    lesson, 「<title>（<lesson>）」, or 「<title>（<lesson> 等 N 课）」 with N all its lessons. A section without
    lessons keeps its title. Pages that list the route itself keep the titles (the position tells them apart)."""
    title = str(section.get("title", ""))
    if title not in shared:
        return title
    lessons = [entry for entry in section.get("entries", ()) if entry.get("kind") == "learning"]
    if not lessons:
        return title
    lesson = str(lessons[0].get("title", ""))
    if len(lessons) == 1:
        return NAME_ONE_LESSON.format(title=title, lesson=lesson)
    return NAME_LESSONS.format(title=title, lesson=lesson, count=len(lessons))


class SectionNames:
    """section_name for the sections of one overview (or route tree); the shared titles are found once, here."""

    def __init__(self, overview: Mapping):
        self._sections = {str(section["id"]): section for section in route_sections(overview)}
        seen: set[str] = set()
        shared: set[str] = set()
        for section in self._sections.values():
            title = str(section.get("title", ""))
            (shared if title in seen else seen).add(title)
        self._shared = frozenset(shared)

    def __call__(self, section: Mapping) -> str:
        return section_name(section, self._shared)

    def of(self, section_id, title: str = "") -> str:
        """The name of the section with this id; ``title`` when the overview has no such section."""
        section = self._sections.get(str(section_id))
        return title if section is None else self(section)


def unlearned_lines(overview: Mapping) -> frozenset:
    """The lines with added content not yet learned (an entry in state "added" or "started")."""
    found = set()
    for section in route_sections(overview):
        for entry in section.get("entries", ()):
            if entry.get("state") in _UNLEARNED:
                line = entry_line(entry)
                if line is not None:
                    found.add(line)
    return frozenset(found)


# ------------------------------------------------------------------ readiness

@dataclass(frozen=True)
class Missing:
    """A new lesson of the route that some short template needs, and its section."""

    entry_id: str
    title: str
    section_id: str
    section_title: str


@dataclass(frozen=True)
class WordBenefit:
    """Distinct extra templates unlocked by this optional word alone, per ability."""

    entry_id: str
    title: str
    gains: tuple[tuple[str, int], ...]
    lesson_gains: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class WordPairBenefit:
    """Only stimuli that no single optional selection would add."""

    entry_ids: tuple[str, str]
    titles: tuple[str, str]
    gains: tuple[tuple[str, int], ...]
    lesson_titles: tuple[str, ...]


@dataclass(frozen=True)
class GapSupplement:
    """One sufficient optional selection for this lesson's currently empty direction."""

    ability: str
    words: tuple[Missing, ...]
    count: int


@dataclass(frozen=True)
class LessonGap:
    """Zero estimates by cause, plus the directions this same lesson still offers."""

    entry_id: str
    content_id: str | None
    title: str
    unavailable: tuple[str, ...]
    background: tuple[str, ...]
    available: tuple[tuple[str, int], ...]
    supplements: tuple[GapSupplement, ...] = ()


@dataclass(frozen=True)
class Verdict:
    """Whether a section can be asked about with what is known (learned, added, ticked).

    ``counts``: (ability, askable questions) summed over the section's lessons,
    abilities in ABILITY_ORDER; ``ready`` False when some lesson has an ability
    with fewer than min(its templates, floor) askable questions; ``missing``:
    the new route lessons that would lift those up to the floor, in route order;
    ``unreachable``: how many needed lessons are not new lessons of this route
    (they cannot be ticked here).
    """

    counts: tuple[tuple[str, int], ...]
    ready: bool
    missing: tuple[Missing, ...] = ()
    unreachable: int = 0
    optional_words: tuple[WordBenefit, ...] = ()
    unavailable: tuple[tuple[str, int], ...] = ()
    additional_optional_words: tuple[WordBenefit, ...] = ()
    selection_gains: tuple[tuple[str, int], ...] = ()
    lesson_gaps: tuple[LessonGap, ...] = ()
    word_pairs: tuple[WordPairBenefit, ...] = ()

    def word_section(self, lines: Mapping[str, str | None]) -> Missing | None:
        """The first missing lesson that lies in a word section (``lines``: section id -> line), else None."""
        return next((item for item in self.missing if lines.get(item.section_id) == WORD), None)


def _ability_rank(ability: str) -> tuple:
    return (ABILITY_ORDER.index(ability) if ability in ABILITY_ORDER else len(ABILITY_ORDER), ability)


def verdict(section: Mapping, readiness, known: Callable[[str], bool], *,
            places: Mapping[str, tuple[int, Missing]], floor: int = READY_FLOOR,
            optional: Collection[str] = (), nearby: Collection[str] = (),
            selected: Collection[str] = ()) -> Verdict | None:
    """The verdict of one section, or None when ``readiness`` (a route_mix.readiness.Readiness) is None or
    lacks one of the section's lessons (the table is not built for them).

    ``known(content id)``: learned, added or ticked; ``places``: content id ->
    (route position, Missing) of the route's new lessons (route_lines builds it).
    Only abilities count (the switched-on choice keys of the mix are not shown).
    Optional sections never enter the bulk action or redirect the next section.
    """
    entries = [entry for entry in section.get("entries", ()) if entry.get("kind") == "learning"]
    lessons = [entry.get("content_id", entry.get("id")) for entry in entries]
    if readiness is None or any(lesson not in readiness for lesson in lessons):
        return None
    totals: dict[str, int] = {}
    added: dict[str, int] = {}
    gains: dict[str, dict[str, int]] = {}
    paired: dict[tuple[str, str], dict[str, int]] = {}
    pair_lessons: dict[tuple[str, str], list[str]] = {}
    by_lesson: dict[str, dict[str, int]] = {}
    titles = {e.get("content_id", e.get("id")): e.get("title") for e in section.get("entries", ())
              if e.get("kind") == "learning"}
    unavailable: dict[str, int] = {}
    grammar = section_line(section) == GRAMMAR
    ready, needed = True, set()
    gaps = []
    for ordinal, lesson in enumerate(lessons, 1):
        absent, background, available = set(), [], []
        supplements = []
        if grammar:
            absent.update(readiness.unavailable_abilities(lesson))
            for ability in absent:
                unavailable[ability] = unavailable.get(ability, 0) + 1
                totals.setdefault(ability, 0)
        for ability, templates in readiness.abilities(lesson).items():
            if is_choice_key(ability):
                continue
            unmet: dict[str, tuple] = {}
            singles: dict[str, set] = {}
            pairs: dict[tuple[str, str], set] = {}
            met = set()
            previously_met = set()
            for sha, requires in templates:
                unknown = tuple(sorted(r for r in requires if not known(r)))
                if not unknown:
                    met.add(sha)
                    if selected and not any(r in selected for r in requires):
                        previously_met.add(sha)
                elif any(cid in optional for cid in unknown):
                    if len(unknown) == 1 and unknown[0] in places:
                        singles.setdefault(unknown[0], set()).add(sha)
                    elif (grammar and len(unknown) == 2
                          and all(cid in optional and cid in places for cid in unknown)):
                        left, right = sorted(unknown, key=lambda cid: places[cid][0])
                        pairs.setdefault((left, right), set()).add(sha)
                elif sha not in unmet or len(unknown) < len(unmet[sha]):
                    unmet[sha] = unknown
            if pairs:
                simpler = met.union(*singles.values())
                for pair, fingerprints in pairs.items():
                    if more := len(fingerprints - simpler):
                        joint = paired.setdefault(pair, {})
                        joint[ability] = joint.get(ability, 0) + more
                        targets = pair_lessons.setdefault(pair, [])
                        if titles[lesson] and titles[lesson] not in targets:
                            targets.append(titles[lesson])
            for cid, fingerprints in singles.items():
                if more := len(fingerprints - met):
                    benefits = gains.setdefault(cid, {})
                    benefits[ability] = benefits.get(ability, 0) + more
                    if grammar and len(lessons) > 1 and titles[lesson]:
                        affected = by_lesson.setdefault(cid, {})
                        affected[lesson] = affected.get(lesson, 0) + more
            unmet = {sha: unknown for sha, unknown in unmet.items() if sha not in met}
            totals[ability] = totals.get(ability, 0) + len(met)
            if grammar:
                if met:
                    available.append((ability, len(met)))
                elif templates:
                    background.append(ability)
                    # Work per direction, before section totals and the three-pair display limit.
                    # A pair cannot be needed to open the first question if a single word suffices.
                    options = {(cid,): hashes for cid, hashes in singles.items()} or pairs
                    if options:
                        best = min(options, key=lambda ids: (
                            -len(options[ids]), -sum(cid in nearby for cid in ids),
                            tuple(places[cid][0] for cid in ids)))
                        supplements.append(GapSupplement(
                            ability, tuple(places[cid][1] for cid in best), len(options[best])))
                else:
                    absent.add(ability)
            # Count a joint gain once and keep an existing version of the same
            # stimulus in the baseline, even if another version uses a new word.
            if selected and (difference := len(met - previously_met)):
                added[ability] = added.get(ability, 0) + difference
            short = min(len(met) + len(unmet), floor) - len(met)
            if short > 0:
                ready = False
                # The cheapest templates first: the fewest unknown lessons, then by those lessons.
                for unknown in sorted(unmet.values(), key=lambda value: (len(value), value))[:short]:
                    needed.update(unknown)
        if absent or background:
            entry = entries[ordinal - 1]
            gaps.append(LessonGap(entry.get("id", lesson), entry.get("content_id"), titles[lesson] or f"第 {ordinal} 课",
                                  tuple(sorted(absent, key=_ability_rank)),
                                  tuple(sorted(background, key=_ability_rank)),
                                  tuple(sorted(available, key=lambda pair: _ability_rank(pair[0]))),
                                  tuple(sorted(supplements, key=lambda s: _ability_rank(s.ability)))))
    missing = sorted((places[lesson] for lesson in needed if lesson in places), key=lambda pair: pair[0])
    ranked = sorted(gains, key=lambda cid: (cid not in nearby, -sum(gains[cid].values()), places[cid][0]))
    extras = tuple(WordBenefit(places[cid][1].entry_id, places[cid][1].title,
                               tuple(sorted(gains[cid].items(), key=lambda pair: _ability_rank(pair[0]))),
                               tuple((titles[lesson], count) for lesson, count in by_lesson.get(cid, {}).items()))
                   for cid in ranked)
    ranked_pairs = sorted(paired, key=lambda pair: (-sum(paired[pair].values()),
                                                   -sum(key in nearby for key in pair),
                                                   tuple(places[key][0] for key in pair)))
    pair_options = []
    for pair in ranked_pairs[:3]:
        a, b = (places[key][1] for key in pair)
        pair_options.append(WordPairBenefit(
            (a.entry_id, b.entry_id), (a.title, b.title),
            tuple(sorted(paired[pair].items(), key=lambda part: _ability_rank(part[0]))),
            tuple(pair_lessons[pair])))
    return Verdict(tuple(sorted(totals.items(), key=lambda pair: _ability_rank(pair[0]))), ready and not unavailable,
                   tuple(item for _, item in missing), sum(lesson not in places for lesson in needed), extras[:2],
                   tuple(sorted(unavailable.items(), key=lambda pair: _ability_rank(pair[0]))), extras[2:],
                   tuple(sorted(added.items(), key=lambda pair: _ability_rank(pair[0]))), tuple(gaps),
                   tuple(pair_options))


def counts_text(counts: Iterable[tuple[str, int]]) -> str:
    """Plan estimate, including background lessons selected but not yet learned."""
    return "按计划学后预计：" + "／".join(f"{ABILITY_SHORT.get(ability, ability)} {count}" for ability, count in counts)


# ------------------------------------------------------------------ the suggestion

@dataclass(frozen=True)
class Suggestion:
    """The section to add first (``title``: its section_name when suggest had the names) and its line (None: a
    section on neither line, 深度优先's route order)."""

    line: str | None
    section_id: str
    title: str
    reason: str = ""


def suggest(nexts: Mapping[str, Mapping | None], unlearned: Collection[str], *, breadth: bool,
            route_next: Mapping | None, positions: Mapping[str, int], grammar_verdict: Verdict | None = None,
            lines: Mapping[str, str | None] | None = None, behind: str | None = None,
            names: SectionNames | None = None) -> Suggestion | None:
    """The line to add first.

    Not ``breadth`` (深度优先, or no orientation chosen): the route's next
    section, as today. Breadth: of the lines with a next section, (a) the only
    line without added-but-unlearned content (``unlearned``) when exactly one
    such line is left, (b) otherwise, when two lines are open and ``behind``
    (the line behind its share of the new-content time, design 12 LS8) names
    one of them, that line, else the line whose next section comes first in
    route order (``positions``: section id -> route position); (c) when that is
    the grammar line and its next section is not ready (``grammar_verdict``), the
    word section (``lines``: section id -> line) of the first lesson it misses,
    with the reason. None when nothing is left. ``names``: the overview's SectionNames (the suggestion's title
    and the reason name the sections by it), None: the plain titles.
    """
    def name(section: Mapping) -> str:
        return names(section) if names is not None else str(section.get("title", ""))

    if not breadth:
        if route_next is None:
            return None
        return Suggestion(section_line(route_next), str(route_next["id"]), name(route_next))
    open_lines = [line for line in LINES if nexts.get(line) is not None]
    if not open_lines:
        return None
    free = [line for line in open_lines if line not in unlearned]
    if len(open_lines) > 1 and len(free) == 1:
        chosen = free[0]
    elif len(open_lines) > 1 and behind in open_lines:
        chosen = behind
    else:
        chosen = min(open_lines, key=lambda line: positions.get(str(nexts[line]["id"]), len(positions)))
    section = nexts[chosen]
    if chosen == GRAMMAR and grammar_verdict is not None and not grammar_verdict.ready:
        first = grammar_verdict.word_section(lines or {})
        if first is not None:
            count = len(grammar_verdict.missing)
            words = names.of(first.section_id, first.section_title) if names is not None else first.section_title
            reason = NOT_READY_REASON.format(grammar=name(section), count=count, words=words)
            return Suggestion(WORD, first.section_id, words, reason)
    return Suggestion(chosen, str(section["id"]), name(section))


# ------------------------------------------------------------------ one overview

@dataclass(frozen=True)
class LineNext:
    """One line's next section (``title``: its section_name) and its verdict (None: no readiness table for its
    lessons)."""

    line: str
    section_id: str
    title: str
    verdict: Verdict | None = None

    @property
    def line_title(self) -> str:
        return LINE_TITLES[self.line]


@dataclass(frozen=True)
class RouteLines:
    """Both lines of one overview: the lines that still have a next section (word first) and the suggestion;
    ``route_next``: the suggestion under 深度优先 (the route's next section), whatever ``breadth`` was."""

    lines: tuple[LineNext, ...] = ()
    suggestion: Suggestion | None = None
    route_next: Suggestion | None = None

    def get(self, line: str) -> LineNext | None:
        return next((item for item in self.lines if item.line == line), None)


def readiness_ids(overview: Mapping) -> tuple[str, ...]:
    """The lessons whose readiness route_lines reads: those of each line's next section."""
    ids = []
    for line in LINES:
        for section in next_sections(overview, 1, line):
            ids.extend(entry.get("content_id", entry.get("id")) for entry in section.get("entries", ())
                       if entry.get("kind") == "learning")
    return tuple(dict.fromkeys(ids))


def route_lines(overview: Mapping, *, readiness=None, ticked: Iterable[str] = (), breadth: bool = False,
                floor: int = READY_FLOOR, behind: str | None = None, names: SectionNames | None = None) -> RouteLines:
    """The two lines of ``overview``; ``readiness``: a Readiness holding readiness_ids(overview), or None
    (no verdicts); ``ticked``: entry ids counted as known besides the learned and added ones (the add
    page's selection and the prerequisites it brings); ``breadth``: the learner's orientation is 广度优先;
    ``behind``: the line behind its share of the new-content time, or None (suggest's rule (b)).
    The lines and the suggestion name their sections by section_name (``names``: the caller's SectionNames of
    this overview, else built here); Missing keeps the plain section title beside its lesson."""
    if names is None:
        names = SectionNames(overview)
    sections = list(route_sections(overview))
    positions = {str(section["id"]): index for index, section in enumerate(sections)}
    lines = {str(section["id"]): section_line(section) for section in sections}
    nexts: dict[str, Mapping | None] = {line: None for line in LINES}
    route_next = None
    for section in sections:
        if not open_section(section):
            continue
        if route_next is None:
            route_next = section
        line = lines[str(section["id"])]
        if line is not None and nexts[line] is None:
            nexts[line] = section
        if route_next is not None and all(nexts.values()):
            break
    if route_next is not None and lines[str(route_next["id"])] is None:
        # The route still asks for a section on neither line first (the kana stage): the lines wait behind it
        # and the suggestion is that section, as today.
        first = Suggestion(None, str(route_next["id"]), names(route_next))
        return RouteLines((), first, first)
    ticked = set(ticked)
    known, places, optional = set(), {}, set()
    newly_selected, enrolled = set(), set()
    position = 0
    for section in sections:
        for entry in section.get("entries", ()):
            content = entry.get("content_id", entry.get("id"))
            if entry.get("state", "new") != "new":
                enrolled.add(content)
                known.add(content)
            elif entry.get("id") in ticked:
                newly_selected.add(content)
                known.add(content)
            elif entry.get("kind") == "learning":
                if section.get("optional") and entry.get("family") == "word":
                    optional.add(content)
                places.setdefault(content, (position, Missing(str(entry.get("id")), str(entry.get("title", "")),
                                                              str(section["id"]), str(section.get("title", "")))))
            position += 1
    if readiness is None:
        verdicts = {}
    else:
        verdicts = {}
        for line, section in nexts.items():
            if section is None:
                continue
            # Prefer words placed just before this section, but only when the
            # individual selection really adds templates in the current mode.
            nearby = set()
            index = positions[str(section["id"])]
            while index and sections[index - 1].get("optional"):
                index -= 1
                nearby.update(e.get("content_id", e.get("id")) for e in sections[index].get("entries", ()))
            verdicts[line] = verdict(section, readiness, known.__contains__, places=places, floor=floor,
                                     optional=optional, nearby=nearby, selected=newly_selected - enrolled)
    shown = tuple(LineNext(line, str(section["id"]), names(section), verdicts.get(line))
                  for line, section in nexts.items() if section is not None)
    suggestion = suggest(nexts, unlearned_lines(overview), breadth=breadth, route_next=route_next,
                         positions=positions, grammar_verdict=verdicts.get(GRAMMAR), lines=lines, behind=behind,
                         names=names)
    thorough = (suggestion if not breadth
                else suggest(nexts, (), breadth=False, route_next=route_next, positions=positions, names=names))
    return RouteLines(shown, suggestion, thorough)


def line_sections(overview: Mapping) -> dict[str, int]:
    """line -> the number of sections on it (None: sections on neither line); for tools and documents."""
    result: dict = {}
    for section in route_sections(overview):
        line = section_line(section)
        result[line] = result.get(line, 0) + 1
    return result


# ------------------------------------------------------------------ per-line progress

@dataclass(frozen=True)
class LineProgress:
    """Progress of one study line (语法 or 词汇表达) over a route, stage, unit or section."""

    line: str
    total: int
    added: int
    started: int
    completed: int

    @property
    def title(self) -> str:
        return PROGRESS_LINE_TITLES.get(self.line, LINE_TITLES.get(self.line, self.line))

    @property
    def new_count(self) -> int:
        return max(0, self.total - self.added)

    @property
    def percent(self) -> int:
        return round(self.completed * 100 / self.total) if self.total else 0


def iter_node_entries(node: Mapping) -> Iterator[Mapping]:
    """Yield every entry under an overview, stage, unit, section or single entry in route order."""
    if "stages" in node:
        for section in route_sections(node):
            yield from section.get("entries", ())
    elif "units" in node:
        for unit in node.get("units", ()):
            for section in unit.get("sections", ()):
                yield from section.get("entries", ())
    elif "sections" in node:
        for section in node.get("sections", ()):
            yield from section.get("entries", ())
    elif "entries" in node:
        yield from node.get("entries", ())
    elif "kind" in node:
        yield node


def node_line_progress(node: Mapping) -> tuple[LineProgress, ...]:
    """Progress per study line (语法 first, then 词汇表达) for any route node; omits empty lines."""
    counts = {line: [0, 0, 0, 0] for line in PROGRESS_LINE_ORDER}
    for entry in iter_node_entries(node):
        line = entry_line(entry)
        if line not in counts:
            continue
        bucket = counts[line]
        bucket[0] += 1
        state = entry.get("state", "new")
        if state != "new":
            bucket[1] += 1
        if state == "started":
            bucket[2] += 1
        elif state == "completed":
            bucket[3] += 1
    return tuple(
        LineProgress(line, total, added, started, completed)
        for line in PROGRESS_LINE_ORDER
        for total, added, started, completed in (counts[line],)
        if total
    )


def line_progress_for(node: Mapping, line: str) -> LineProgress | None:
    """Progress of ``line`` (GRAMMAR or WORD) under ``node``, or None when ``node`` has no such items."""
    return next((item for item in node_line_progress(node) if item.line == line), None)


def line_progress_text(progress: LineProgress) -> str:
    """Detailed single-line summary for route summary cards and stage/unit detail pages."""
    head = f"{progress.title}：初学完成 {progress.completed}/{progress.total} 项（{progress.percent}%）"
    mid = f" · 学习中 {progress.started} 项" if progress.started else ""
    return f"{head}{mid} · 已加入 {progress.added}/{progress.total} 项"


def line_progress_compact(progress: LineProgress, *, include_added: bool = True) -> str:
    """Compact single-line summary for tree rows."""
    head = f"{progress.title} 初学完成 {progress.completed}/{progress.total}（{progress.percent}%）"
    parts = [head]
    if progress.started:
        parts.append(f"学习中 {progress.started}")
    if include_added:
        parts.append(f"已加 {progress.added}")
    return " · ".join(parts)


def line_progress_lines(node: Mapping) -> tuple[str, ...]:
    """Formatted per-line progress strings for a route, stage, unit or section."""
    return tuple(line_progress_text(item) for item in node_line_progress(node))

