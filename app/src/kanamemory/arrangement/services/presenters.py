"""ArrangementPresenter: display models of the orientation screen, the home rows and "时间与进度".

Application layer without SQL and without writes: it reads through the
preferences service, the study clock's event source, the dispatcher and the
store's public read methods, and composes display.* models. Instants are
passed in or supplied by the assembly's clock. The caller supplies RouteFacts.
Strict whole-section notes also check live membership through the scope catalogue.

Cost: home_model under thorough or a missing orientation is one settings
read. Under breadth it reads the clock window the dispatcher keeps
(StoreEventSource.clock_events, incremental) up to three times at the same
revision (window_cut, today, learned: the later ones are memory hits), plus
a cached lesson lookup of newly seen course units and the indexed origin
lookups of the few new-learning candidates not yet known to be old.
progress_model reads its 7 days in full (StoreEventSource.period) and the
pass rates from a bounded tail of each log, only when the records page opens.
The focus: home_focus is one settings read without a focus; only
with a focus scope does it resolve the scope (cached per store revision by
the catalogue), and only when it resolves does it read, through the
injected sources.due_reviews.DueReviews, the due reviews 继续学习 can serve
for "重点之外到期 N 题". home_model reads the focus only under breadth, and only
when it would show the section note (to point it at the scope's next section).
focus_buttons (设为重点 on the route, node and library pages) is one settings
read for a whole page plus the catalogue's titles (cached per revision).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from dataclasses import replace

from ..display import (ANSWERED_TODAY_TEXT, RECENT_UNITS_NOTE, BREADTH_TEXT, CHANGED_TEXT, BREADTH_TITLE, CANCEL_FOCUS, COURSE_REVIEW_TITLE, DEPTH_TITLES,
                       DIRECTION_TITLES, FOCUS_SET_TEXT, INVITE_TEXT, UNCHOSEN_TEXT, KANA_TILT_TITLES, KEEP_TEXT, KEEP_TITLE,
                       LINE_TILT_TITLES, LineTiltOption,
                       NO_REVIEWS_TEXT, NO_SCOPE_TITLE, PASS_RATE_REVIEWS, PLAN_UNCHANGED_TEXT, SCOPE_GONE_TEXT,
                       SCOPE_GONE_TITLE, SCOPE_KIND_TITLES, SCOPE_TEXT, SET_FOCUS, SINGLE_KIND_UNCHANGED_TEXT,
                       THOROUGH_TEXT, THOROUGH_TITLE, TILT_TITLES, DayMinutes, DepthOption, FocusButtonModel,
                       FocusModel, FocusRowModel, HomeRowsModel, KanaTiltOption, OrientationModel, OrientationOption,
                       ProgressModel, ReviewFigures, ScopeOption, SectionNote, TiltOption,
                       EXTRA_DUE_FIRST, EXTRA_HEADER, EXTRA_INTRO_AFTER_DUE, EXTRA_INTRO_TEXT, PART_COUNT, PART_EMPTY,
                       PART_TITLES, PAUSE_EXCEPTIONS, PAUSE_SCOPE, PAUSED_BOTH_LINE, PAUSED_ITEMS_LINE, PAUSED_LINE,
                       FOCUS_PAUSED_TEXT, PAUSED_MEMBERS_ROW, RESTORE_SCOPE, SCOPE_PAUSED_TEXT,
                       SCOPE_DONE_EXTRA, SCOPE_DONE_OUTSIDE, ExtraPartsModel, OnlySwitchModel, PartOption,
                       PauseChooserModel, PausedModel, PausedRow, ScopeDoneModel)
from ..model import (KANA_DIRECTION_KINDS, CourseBacklog, Focus, FocusScope, KanaDirection, KanaTilt, LineTilt, Orientation,
                     RouteFacts, Tilt, Unit)
from ..rules.clock import charges
from ..rules.lines import LINE_WEIGHTS, period_usage
from ..rules.depth import GROUP_TITLES, LEVELS, KanaDepth, switched_groups
from ..rules.review_filter import Apart
from ..rules.shares import KANA_WEIGHTS, TILT_WEIGHTS
from ..settings import MAX_EXCLUDED, MAX_EXCLUDED_MEMBERS

DAYS = 7
# A read from this far back covers the 7 study days (each at most 25 hours) and the time of today.
_PERIOD_REACH = timedelta(days=DAYS + 1)
# The pass rates look only at this many of the newest rows of each answer log: the read is
# bounded, and a direction with fewer than PASS_RATE_REVIEWS reviews among them shows the rate of those it has.
PASS_RATE_REACH = 2000


_SCOPE_LIMIT = f"已暂停 {MAX_EXCLUDED} 个范围。请先在「学习重点」的「暂不复习」列表恢复一个范围，再添加其他范围。"


def _member_capacity(members, paused, used: int) -> tuple[int, str]:
    """Mirror set_members_paused: only new, valid ids outside paused scopes use slots."""
    needed = sum(1 for key in members or () if isinstance(key, str) and 1 <= len(key) <= 1024
                 and key not in paused)
    free = MAX_EXCLUDED_MEMBERS - used
    if needed <= free:
        return needed, ""
    return needed, (f"还需暂停 {needed} 项，单项名额只剩 {free} 个（上限 {MAX_EXCLUDED_MEMBERS} 项）。"
                    "请先在学习路线恢复部分单项，或在「学习重点」的「暂不复习」列表恢复全部单项，再试一次。")


def minutes(seconds: float) -> int:
    """Whole minutes of charged seconds, rounded half up."""
    return int((seconds + 30.0) // 60.0)


def _joined(groups: Iterable[str]) -> str:
    return "与".join(GROUP_TITLES[group] for group in groups)


def consequence(off: tuple[str, ...], on: tuple[str, ...], stopping: int, *,
                in_force: Iterable[str] = (), after: Iterable[str] | None = None, single_kind: bool = False) -> str:
    """The description for a depth choice: groups switched off (with the due count) and on.

    ``in_force`` / ``after``: the kinds the current practice plan uses now
    and would use after the choice (practice_preferences.
    enabled_preference_kinds). When the mixed switches change but those kinds
    stay the same (a single-kind plan, or a word-only mixed plan), the
    choice changes nothing the learner practises now, and the sentence says
    so instead of naming groups and due counts; ``single_kind`` (the plan is
    one kind, not a mixed practice) picks the wording.
    """
    if (off or on) and after is not None and set(after) == set(in_force):
        return SINGLE_KIND_UNCHANGED_TEXT if single_kind else PLAN_UNCHANGED_TEXT
    parts = []
    if off:
        parts.append(f"会停掉{_joined(off)}的练习：现有 {stopping} 道到期题不再出现，到期时间不变；"
                     "以后改回时它们会一次回来。")
    if on:
        parts.append(f"会打开{_joined(on)}的练习。")
    return "".join(parts) or "与现在的题型开关相同。"


def no_new_content(*, has_work: bool, teaching_ready: int, overview: Mapping, others_in_progress: bool) -> bool:
    """the "nothing new to start" (已加入的内容都学过了), from facts the home page already read.

    The whole rule; the caller passes facts only. True only when all hold:
    ``has_work``: the home page has work (with none, the home offers the
    next section anyway and says nothing here); ``teaching_ready``: the
    home page's "可开始初学" count (home_counts' ``instruction``: queued and
    not yet queued lesson teaching, of every route) is 0; ``overview``:
    StudyPathService.overview() of the current route has no entry of any kind
    (lesson, kana, reference) in state "added" or "started" (added but not
    yet learned: still new, whether or not it can start now);
    ``others_in_progress``: no other enabled route has a section in progress
    (its added content may still be unlearned) is False.

    It errs towards False: the sentence must not be shown while added content
    is still unlearned somewhere. Known gaps: kana
    added outside any route are not seen (the note can then show); added
    content that is blocked keeps the note away although it cannot start; two
    unscored first checks today (pending questions) are not known on the home
    page.
    """
    if not has_work or teaching_ready > 0 or others_in_progress:
        return False
    return not any(entry.get("state") in {"added", "started"}
                   for stage in overview.get("stages", ()) for unit in stage.get("units", ())
                   for section in unit.get("sections", ()) for entry in section.get("entries", ()))


def scope_line(title: str | None, resolves: bool, *, only: bool = False) -> str:
    """Name the scope without promising unrestricted practice when its old limit still applies."""
    if not resolves and only:
        return "原学习范围已失效，请重新选择或取消重点"
    return (title or SCOPE_GONE_TITLE) if resolves else f"{title or SCOPE_GONE_TITLE}（{SCOPE_GONE_TEXT}）"


def _stage_label(title: str | None, live: str | None) -> str | None:
    """Keep a snapshot's original name alongside a changed catalogue label."""
    if not title or not live or live == title:
        return title
    return live if live.startswith(title + "（") else f"{title} · 现为「{live}」"


def focus_line(focus: Focus, scope_title: str | None, *, breadth: bool) -> str | None:
    """the home row "重点：<scope> · <tilt>": only the parts that are set and act; None without any.

    ``scope_title`` is scope_line() of the focus scope (None without a
    scope). The tilts act only under breadth (``breadth``); the even tilt
    and the normal kana tilt are not a focus, nor the line tilt 正常.
    """
    parts = [scope_title] if focus.scope is not None and scope_title else []
    if breadth and focus.tilt is not Tilt.EVEN:
        parts.append(TILT_TITLES[focus.tilt])
    if breadth and focus.kana is not KanaTilt.NORMAL:
        parts.append(KANA_TILT_TITLES[focus.kana])
    if breadth and focus.lines is not LineTilt.EVEN:
        parts.append(LINE_TILT_TITLES[focus.lines])
    return "重点：" + " · ".join(parts) if parts else None


def tilt_options() -> tuple[TiltOption, ...]:
    """The five tilts with the share each means (new:review), e.g. 多学新的 70:30."""
    return tuple(TiltOption(tilt, TILT_TITLES[tilt], f"{new}:{review}", f"{TILT_TITLES[tilt]} {new}:{review}")
                 for tilt, (new, review) in TILT_WEIGHTS.items())


def kana_tilt_options() -> tuple[KanaTiltOption, ...]:
    """The three kana tilts with the share each means inside review (course:kana), e.g. 假名少 85:15."""
    return tuple(KanaTiltOption(kana, KANA_TILT_TITLES[kana], f"{course}:{share}",
                                f"{KANA_TILT_TITLES[kana]} {course}:{share}")
                 for kana, (course, share) in KANA_WEIGHTS.items())


def line_tilt_options() -> tuple[LineTiltOption, ...]:
    """The three line tilts with the share each means inside the course (word:grammar), e.g. 词汇多 85:15."""
    return tuple(LineTiltOption(tilt, LINE_TILT_TITLES[tilt], f"{word}:{grammar}",
                                f"{LINE_TILT_TITLES[tilt]} {word}:{grammar}")
                 for tilt, (word, grammar) in ((tilt, LINE_WEIGHTS[tilt.value]) for tilt in LineTilt))


def _pass(ratings: list[int]) -> tuple[int | None, int]:
    if not ratings:
        return None, 0
    return int(100 * sum(rating > 1 for rating in ratings) / len(ratings) + 0.5), len(ratings)


class ArrangementPresenter:
    """Display models for one learner store; every call is read-only."""

    def __init__(self, store, preferences, events, dispatcher, launch, *, focus=None, due=None,
                 review_filter=None, clock=None):
        self._store = store
        self._preferences = preferences   # services.preferences.ArrangementPreferences
        self._events = events             # sources.events.StoreEventSource
        self._dispatcher = dispatcher     # services.dispatch.ShareDispatcher
        self._launch = launch             # services.launch_notes.LaunchNotes
        self._focus = focus               # services.focus.FocusService, or None (then no focus is shown)
        self._due = due                   # sources.due_reviews.DueReviews, or None (then no "重点之外到期")
        self._filter = review_filter      # services.review_filter.ReviewFilterService, or None (no switches shown)
        self._clock = clock

    # Study days -----------------------------------------------------------

    def study_days(self, now: datetime) -> tuple[str, ...]:
        """The last 7 study days including today, oldest first (keys as ClockEvent.day)."""
        today = self._store.study_day(now)
        return tuple((today - timedelta(days=back)).isoformat() for back in range(DAYS - 1, -1, -1))

    # -------------------------------------------------------------------

    def orientation_model(self, now: datetime, *, changed: Orientation | None = None) -> OrientationModel:
        """The orientation screen with the kana depth choice; the numbers are the cards due at ``now``."""
        chosen = self._preferences.chosen_orientation()
        depth = self._preferences.depth
        preferences = depth.preferences()
        current = depth.level(preferences)
        stopping = depth.stopping_due(now, preferences)
        in_force = depth.kinds_in_force(preferences)
        single = depth.single_kind(preferences)
        options = []
        for level in LEVELS:
            preview = depth.preview(level, preferences)
            off, on = switched_groups(preferences["mixed_kinds"], preview["mixed_kinds"])
            text = consequence(off, on, stopping[level], in_force=in_force, after=depth.kinds_in_force(preview),
                               single_kind=single)
            options.append(DepthOption(level, DEPTH_TITLES[level], text, stopping[level]))
        if current is None:
            options.append(DepthOption(None, KEEP_TITLE, KEEP_TEXT, 0))
        return OrientationModel(
            chosen=chosen,
            orientations=(OrientationOption(Orientation.BREADTH, BREADTH_TITLE, BREADTH_TEXT),
                          OrientationOption(Orientation.THOROUGH, THOROUGH_TITLE, THOROUGH_TEXT)),
            depths=tuple(options), current_depth=current,
            preselected=chosen or Orientation.THOROUGH,
            recommended=Orientation.BREADTH if chosen is None else None,
            notice=CHANGED_TEXT.format(title=BREADTH_TITLE if changed is Orientation.BREADTH else THOROUGH_TITLE)
            if changed is not None else None,
            breadth_depth=KanaDepth.RECOGNITION if chosen is None else current,
            thorough_depth=current)

    def orientation_due(self) -> bool:
        """Whether the orientation screen should open by itself (a fresh install's first study).

        True when the orientation was never chosen, the store has no answer
        in any of the three logs and no teaching mark, and the screen was not
        shown in this launch. One settings read, then tail reads.
        """
        if not self._launch.may_show_orientation() or self._preferences.chosen_orientation() is not None:
            return False
        return not self._events.has_history()

    def showed_orientation(self) -> None:
        """Record that the fresh-install orientation screen was shown in this launch."""
        self._launch.showed_orientation()

    # ---------------------------------------------------------

    def home_model(self, now: datetime, route: RouteFacts, *, no_new_content: bool = False,
                   include_overview: bool = False, route_id: str | None = None) -> HomeRowsModel:
        """The home rows; ``no_new_content()``: no_new_content of the facts the home page read.

        The lines come from the clock window the dispatcher keeps; a number
        is never shown wrong: when a source hit its row limit inside the
        window (StoreEventSource.window_cut) and the window does not hold
        every event of the 7 study days, the "近 7 天新学" part is left out
        (the route part stays), and when it does not hold all of today, the
        usage line is left out. The records page reads in full (period()).
        The section note points at the focus scope's next section when the scope
        still has a section not added, else at the route's.
        """
        chosen = self._preferences.chosen_orientation()
        if chosen is not Orientation.BREADTH and not include_overview:
            return HomeRowsModel(invite=chosen is None, invite_text=UNCHOSEN_TEXT if chosen is None else None)
        days = self.study_days(now)
        cut = self._events.window_cut(now)
        # The window drops every event at or before its cut: it holds all of a study day after the cut's day.
        held_from = None if cut is None else self._store.study_day(cut).isoformat()
        usage_line = total_minutes = None
        if held_from is None or held_from < days[-1]:
            today = self._dispatcher.today(now, days[-1])
            total_minutes = minutes(today.new + today.course + today.kana)
            spent = (minutes(today.new), minutes(today.course), minutes(today.kana))
            if any(spent):
                usage_line = f"今日 新内容 {spent[0]} 分 · 课程复习 {spent[1]} 分 · 假名练习 {spent[2]} 分"
        lessons = len(self._events.learned(now, days).lessons) if held_from is None or held_from < days[0] else None
        if chosen is not Orientation.BREADTH:
            return HomeRowsModel(invite=chosen is None, invite_text=UNCHOSEN_TEXT if chosen is None else None,
                                 total_minutes=total_minutes, recent_lessons=lessons)
        return HomeRowsModel(progress_line=self._progress_line(route, lessons), usage_line=usage_line,
                             note=self._note(route, no_new_content, route_id, now),
                             usage_note=RECENT_UNITS_NOTE if usage_line else None, breadth=True,
                             total_minutes=total_minutes, recent_lessons=lessons)

    # -------------------------------------------------------------------

    def _pending_strict_scope(self, scope: FocusScope) -> bool:
        """Before backfill, the strict filter can differ from the group a pause targets."""
        if scope.kind != "node":
            return False
        catalog = self._focus.catalog
        saved = getattr(catalog, "preserved_counts", None)
        strict = getattr(catalog, "strict_changes", None)
        return (callable(saved) and callable(strict) and saved(scope) is None
                and strict(scope) is not None)

    def _focus_scope_line(self, state, *, only: bool) -> str:
        if getattr(state, "unconfirmed", False) is True:
            return "无法确认原小节成员，请取消重点后重新选择"
        title = state.title
        if state.resolves and state.scope.kind == "node":
            title = _stage_label(title, self._stage_titles(duplicates_only=True).get(state.scope))
        return scope_line(title, state.resolves, only=only)

    def home_focus(self, now: datetime, *, course_kinds: Iterable[str] = (), kana_kinds: Iterable[str] | None = None,
                   course_exclude: Iterable[str] = (), unqueued_course=None, apart=None) -> FocusRowModel | None:
        """The home page's focus row under every orientation, None without a focus.

        ``apart``: the apart counts the caller already computed, else computed here when
        只做范围内 acts.

        One settings read without a focus (the even tilt, the normal kana
        tilt and no scope); with one, also the orientation; only when the
        scope resolves (cached per revision) are the due reviews read for
        "重点之外到期 N 题" (outside_due). What the home page already has is
        handed in: ``course_kinds`` the enabled course question kinds,
        ``kana_kinds`` the kana practice kinds in force (the pending queue's
        kinds; None: the kinds in force of the stored practice preferences,
        KanaDepthSetting.kinds_in_force), ``course_exclude`` LearningStore.
        availability().unavailable_ids, ``unqueued_course`` the (content id,
        ability) pairs without a question for which the home's unqueued
        preview planned one under the enabled kinds (None: not known, see
        DueReviews.course).
        """
        if self._focus is None:
            return None
        focus = self._focus.focus()
        if focus.is_default:
            return None
        breadth = self._preferences.chosen_orientation() is Orientation.BREADTH
        state = self._focus.scope_state(focus) if focus.scope is not None else None
        only = state is not None and self._filter is not None and self._filter.only_acts(now)
        label = None if state is None else self._focus_scope_line(state, only=only)
        if only and state.resolves and self._pending_strict_scope(state.scope):
            label = "原名单尚未同步，普通复习仍按原名单"
        line = focus_line(focus, label, breadth=breadth)
        if line is None:
            return None
        contents = self._focus.scope_contents(focus) if state is not None and state.resolves else None
        if only:
            line += " · " + OnlySwitchModel(True).only_title   # 只做范围内 acts
        if contents is None or self._due is None:
            return FocusRowModel(line, only=only)
        if kana_kinds is None:
            kana_kinds = self._preferences.depth.kinds_in_force(self._preferences.depth.preferences())
        if only:
            # under 只做范围内 the due work outside is counted apart (due work of a paused part
            # counts in the 暂不复习 line only).
            apart = apart or self.apart(now, course_kinds=course_kinds, kana_kinds=kana_kinds,
                                        course_exclude=course_exclude, unqueued_course=unqueued_course)
            outside = apart.outside
            return FocusRowModel(line, outside_due=outside, outside_due_line=SCOPE_DONE_OUTSIDE.format(count=outside),
                                 only=True)
        outside = self.outside_due(now, contents, course_kinds=course_kinds, kana_kinds=kana_kinds,
                                   course_exclude=course_exclude, unqueued_course=unqueued_course)
        return FocusRowModel(line, outside_due=outside, outside_due_line=f"重点之外到期 {outside} 题")

    # ---------------------------------------------------

    def due_members(self, now: datetime, *, course_kinds: Iterable[str] = (), kana_kinds: Iterable[str] | None = None,
                    course_exclude: Iterable[str] = (), unqueued_course=None) -> list[str]:
        """The scope member of each due review 继续学习 can serve under the kinds (DueReviews; one entry per review)."""
        if self._due is None:
            return []
        if kana_kinds is None:
            kana_kinds = self._preferences.depth.kinds_in_force(self._preferences.depth.preferences())
        return [*self._due.course(now, course_kinds, unavailable=course_exclude, plannable=unqueued_course),
                *self._due.kana(now, kana_kinds)]

    def apart(self, now: datetime, **kinds):
        """the apart counts (rules/review_filter.Apart) of the due reviews at ``now``; zeros without switches.

        ``kinds``: due_members' keyword arguments (the kinds and availability the caller uses)."""
        if self._filter is None:
            return Apart()
        setting = self._filter.setting()
        if (not setting.excluded and not setting.excluded_members
                and not (setting.only and self._filter.only_acts(now))):
            return self._filter.apart(now, ())
        return self._filter.apart(now, self.due_members(now, **kinds))

    @staticmethod
    def paused_line(apart) -> str | None:
        """the 暂不复习 summary line while any scope or tree item is paused, else None."""
        parts = apart.paused_parts
        items = getattr(apart, "paused_items", 0)
        if parts and items:
            return PAUSED_BOTH_LINE.format(parts=parts, items=items, count=apart.paused_due)
        if parts:
            return PAUSED_LINE.format(parts=parts, count=apart.paused_due)
        if items:
            return PAUSED_ITEMS_LINE.format(items=items, count=apart.paused_due)
        return None

    @staticmethod
    def scope_done(apart, *, extra_available: bool) -> ScopeDoneModel:
        """the page 范围内的都做完了 from the apart counts and whether something inside can be practised."""
        return ScopeDoneModel(SCOPE_DONE_OUTSIDE.format(count=apart.outside) if apart.outside else None,
                              SCOPE_DONE_EXTRA if extra_available else None)

    @staticmethod
    def extra_parts(counts, *, due: int = 0) -> ExtraPartsModel:
        """The page 加练 from services.extra_parts.ExtraParts.counts. ``due``: the questions answerable now as
        the home page counts them, kana and course alike (HomeOverviewService.ready_total); entering serves them
        first through the main dispatch, scored as usual, and the page says so in its first line."""
        options = []
        for item in counts:
            title = PART_TITLES[item.part.value]
            caption = (PART_COUNT.format(title=title, count=item.count) if item.count
                       else PART_EMPTY.format(title=title))
            options.append(PartOption(item.part.value, caption, item.count))
        if due > 0:
            return ExtraPartsModel(tuple(options), header=EXTRA_HEADER, text=EXTRA_INTRO_AFTER_DUE,
                                   due_line=EXTRA_DUE_FIRST.format(count=int(due)))
        return ExtraPartsModel(tuple(options), header=EXTRA_HEADER, text=EXTRA_INTRO_TEXT)

    def _stage_titles(self, *, duplicates_only: bool = False) -> dict[FocusScope, str]:
        """Qualify duplicates against the full catalogue, before filtering or reordering rows."""
        catalog = self._focus.catalog if self._focus is not None else None
        reader = getattr(catalog, "stage_choices", None)
        if not callable(reader):
            return {}
        titles = {item.scope: item.title for item in reader()}
        groups = {}
        for scope, title in titles.items():
            groups.setdefault(title, []).append(scope)
        for title, scopes in groups.items():
            if len(scopes) < 2:
                if duplicates_only:
                    del titles[scopes[0]]
                continue
            for number, scope in enumerate(sorted(scopes, key=lambda s: s.id), 1):
                route, _ = FocusScope.split_node(scope.id)
                path = catalog.title(FocusScope("route", route)) or route
                titles[scope] = f"{title}（{path} · 同名阶段 {number}）"
        return titles

    def stage_row_labels(self, route_id: str) -> dict[str, str]:
        """Disambiguate only duplicated titles, using the same numbering as the restore list."""
        labels = {}
        for scope, title in self._stage_titles(duplicates_only=True).items():
            route, node = FocusScope.split_node(scope.id)
            if route == route_id:
                labels[node] = title
        return labels

    def pause_chooser(self) -> PauseChooserModel:
        """添加… under 暂不复习: the focus scope's chooser plus enabled route stages, minus the paused ones."""
        setting = self._filter.setting() if self._filter is not None else None
        paused = set(setting.excluded) if setting is not None else set()
        catalog = self._focus.catalog if self._focus is not None else None
        node_kind = getattr(catalog, "node_kind", None)
        choices = []
        full = len(paused) >= MAX_EXCLUDED
        stages = {} if full else self._stage_titles()
        notices = [_SCOPE_LIMIT] if full else []
        for option in self.focus_model().scopes:
            scope, title = option.scope, option.title
            if scope is None or scope in paused:
                continue
            # A unit or section expands into individual pauses. Check the same
            # list as pause(), including members already covered by a route.
            if (setting is not None and scope.kind == "node" and callable(node_kind)
                    and node_kind(scope) in {"unit", "section"}):
                members = catalog.members(scope)
                count, warning = _member_capacity(
                    members, self._filter.paused_members(setting), len(setting.excluded_members))
                if warning:
                    notices.append("当前小节或单元无法添加。" + warning)
                if not count or warning:
                    continue
                missing = getattr(catalog, "unconfirmed_core_section", None)
                if setting.only and callable(missing) and missing(scope):
                    title = "当前分组（无法确认原小节成员）"
                elif setting.only and self._pending_strict_scope(scope):
                    title += "（暂停当前分组，原名单尚未同步）"
                elif getattr(catalog, "preserved_counts", lambda _: None)(scope) is not None:
                    title += "（暂停原名单中可用的内容）"
            elif full:
                continue
            choices.append((scope, stages.get(scope, title)))
        seen = paused | {scope for scope, _ in choices}
        choices.extend((scope, title) for scope, title in stages.items() if scope not in seen)
        model = PauseChooserModel(_unique_titles(choices))
        if notices:
            prompt = model.text if choices else "暂无可添加的内容。"
            return replace(model, text="\n".join([*notices, prompt]))
        return model

    def _paused_titles(self, members) -> dict[FocusScope, str]:
        """Use the same names on restore rows and the cards pointing to them."""
        catalog = self._focus.catalog
        stages = self._stage_titles() if any(s.kind == "node" for s in members) else {}
        labels = []
        for scope, ids in members.items():
            title = _stage_label(catalog.title(scope), stages.get(scope))
            labels.append((scope, scope_line(title, ids is not None)))
        return {o.scope: o.title for o in _unique_titles(labels)}

    def _paused_model(self, focus_scope: FocusScope | None = None) -> PausedModel | None:
        if self._filter is None or self._focus is None:
            return None
        setting = self._filter.setting()
        catalog = self._focus.catalog
        members = {s: catalog.members(s) for s in setting.excluded}
        titles = self._paused_titles(members)
        rows = []
        for scope, title in titles.items():
            ids = members[scope]
            # restore() clears individual pauses inside this scope, but leaves other scopes intact.
            others = {key: values for key, values in members.items()
                      if key != scope and ids and values and not ids.isdisjoint(values)}
            if others:
                extent = "全部" if ids <= frozenset().union(*others.values()) else "部分"
                sources = "、".join(f"「{titles[key]}」" for key in others)
                title += f"\n取消本项后，{extent}内容仍暂停。请在本列表恢复{sources}。"
                rows.append(PausedRow(scope, title, restore="取消本项暂停"))
            else:
                rows.append(PausedRow(scope, title))
        full = len(rows) >= MAX_EXCLUDED
        paused_items = len(setting.excluded_members)
        # The stored focus can be a unit or section, even when no scope slots remain.
        can_add = not full
        warning = ""
        node_kind = getattr(catalog, "node_kind", None)
        if (full and focus_scope is not None and focus_scope not in members
                and focus_scope.kind == "node" and callable(node_kind)
                and node_kind(focus_scope) in {"unit", "section"}):
            count, warning = _member_capacity(
                catalog.members(focus_scope), self._filter.paused_members(setting), paused_items)
            can_add = bool(count and not warning)
        return PausedModel(
            tuple(rows),
            can_add=can_add,
            full_text=(_SCOPE_LIMIT + warning) if not can_add else None,
            paused_items_count=paused_items,
            paused_items_text=PAUSED_MEMBERS_ROW.format(count=paused_items) if paused_items else "",
        )

    def outside_due(self, now: datetime, scope_contents, *, course_kinds: Iterable[str], kana_kinds: Iterable[str],
                    course_exclude: Iterable[str] = (), unqueued_course=None) -> int:
        """N of "重点之外到期 N 题": the due reviews outside the scope that 继续学习 can serve.

        As far as the kinds go (sources.due_reviews.DueReviews): course
        abilities due at ``now`` that an enabled question kind
        (``course_kinds``) serves, kana cards due at ``now`` whose direction a
        kana practice kind in force (``kana_kinds``) serves; never suspended
        or paused items, never unavailable content (``course_exclude`` and
        the kana due list's own filter). Inside the scope means a member of
        ``scope_contents`` (the lesson, or the kana entry of the card). An
        ability without a pending question counts when the enabled kinds plan
        a question for its lesson (``unqueued_course``, the home preview's
        planning). It is a count of due work, not of questions answerable
        this minute: an anti-leak wait of a few minutes or a queue not yet
        built does not remove an item, and a due review held back for another
        reason (an unmet prerequisite, material under review, no Japanese
        input) is still counted.
        """
        course = self._due.course(now, course_kinds, unavailable=course_exclude, plannable=unqueued_course)
        kana = self._due.kana(now, kana_kinds)
        return sum(member not in scope_contents for member in (*course, *kana))

    def focus_model(self) -> FocusModel:
        """The orientation screen's third part: tilts, kana tilts and the scope choices.

        Read-only: one settings read for the focus, and the scope catalogue's
        choices (each enabled route, each usable library, each family). The
        stored scope is offered (second, after none) also when the choices
        do not hold it, so confirming the screen untouched keeps it.
        """
        focus = self._focus.focus() if self._focus is not None else Focus()
        state = self._focus.scope_state(focus) if self._focus is not None and focus.scope is not None else None
        choices = [(choice.scope, choice.title) for choice in self._focus.catalog.choices()] \
            if self._focus is not None else []
        switch = None
        if state is not None and self._filter is not None:
            setting = self._filter.setting()
            acts = state.resolves or self._filter.only_members(setting) is not None
            switch = OnlySwitchModel(setting.only, acts=acts)
        if state is None:
            line, resolves = f"现在：{NO_SCOPE_TITLE}", True
        else:
            label = self._focus_scope_line(state, only=bool(switch and switch.on and switch.acts))
            line, resolves = f"现在：{label}", state.resolves
            if all(scope != state.scope for scope, _ in choices):
                choices.insert(0, (state.scope, label))
        changes = []
        if state is not None and state.resolves and state.scope.kind == "node":
            compare = getattr(self._focus.catalog, "preserved_counts", None)
            counts = compare(state.scope) if callable(compare) else None
            comparison = None
            if counts is not None:
                details = getattr(self._focus.catalog, "preserved_changes", None)
                comparison = details(state.scope) if callable(details) else None
            elif switch is not None and switch.on and switch.acts:
                strict = getattr(self._focus.catalog, "strict_changes", None)
                comparison = strict(state.scope) if callable(strict) else None
                if comparison is not None:
                    counts = comparison[0]
                    line += "\n原名单尚未同步。「只做范围内」生效时，普通复习仍按原名单。"
                    line += "如需使用当前分组，请取消重点后重新选择。"
            if counts is not None:
                saved, available, added = counts
                if comparison and comparison[0] == counts:
                    labels = {"retained": "仍在原重点，已不在当前分组", "added": "分组新增，未纳入重点",
                              "unavailable": "保留原记录，目前不可用"}
                    for key, count, titles in comparison[1]:
                        changes.extend(f"{labels[key]} · {title}" for title in titles)
                        if count > len(titles):
                            changes.append(f"{labels[key]} · {count - len(titles)} 项暂无名称")
                line += f"\n原重点共 {saved} 项，目前可用 {available} 项。"
                if added is None:
                    line += "新版路线已没有原来的分组。"
                elif added:
                    line += f"新版分组新增的 {added} 项未自动纳入重点。"
                if not available and switch is not None and switch.on:
                    line += f"想先练其他内容，可选「{switch.turn_off}」，原重点会保留。"
        return FocusModel(focus=focus, tilts=tilt_options(), kana_tilts=kana_tilt_options(),
                          line_tilts=line_tilt_options(),
                          scopes=(ScopeOption(None, NO_SCOPE_TITLE), *_unique_titles(choices)),
                          scope_line=line, scope_resolves=resolves, only_switch=switch, paused=self._paused_model(focus.scope),
                          scope_changes=tuple(changes))

    def focus_buttons(
        self,
        scopes: Iterable[FocusScope],
        *,
        known_resolves: Mapping[FocusScope, bool] | None = None,
        include_pause: bool = True,
    ) -> tuple[FocusButtonModel | None, ...]:
        """设为重点 / 取消重点 and (when ``include_pause`` is True) 暂不复习 / 恢复复习.

        One settings read each for focus and review filter (when included) for
        the whole page. One model per scope, in order: ``current`` when it is
        the stored focus scope; ``paused`` when a review filter is wired and
        ``include_pause`` is True (None otherwise). None (no controls) when it
        is neither focused nor paused and does not resolve; the titles are read
        from the catalogue, cached per revision (or taken from
        ``known_resolves`` when the caller already resolved the object).
        """
        if self._focus is None:
            return tuple(None for _ in scopes)
        stored = self._focus.focus().scope
        setting = self._filter.setting() if (include_pause and self._filter is not None) else None
        paused_set = set(setting.excluded) if setting is not None else None
        node_kind = getattr(self._focus.catalog, "node_kind", None)
        individual = frozenset(setting.excluded_members) if setting is not None else frozenset()
        covered = None  # Resolve excluded scopes once, only on pages that need their members.
        scope_members = {}
        paused_titles = None
        paused_members_all = individual
        at_limit = paused_set is not None and len(paused_set) >= MAX_EXCLUDED
        models = []
        for scope in scopes:
            is_focused = scope == stored
            is_paused = paused_set is not None and scope in paused_set
            if is_focused:
                resolves = True
            elif known_resolves is not None and scope in known_resolves:
                resolves = bool(known_resolves[scope])
            else:
                resolves = self._focus.catalog.title(scope) is not None
            # Restoring a scope cannot remove a different scope covering its members.
            kind = (node_kind(scope) if setting is not None and scope.kind == "node"
                    and callable(node_kind) else None)
            group = kind in {"unit", "section"}
            library = scope.kind == "library" and setting is not None
            track_overlap = (group or (kind == "stage" and bool(paused_set))
                             or (library and bool(paused_set or individual)))
            members = self._focus.catalog.members(scope) if track_overlap else None
            if covered is None and paused_set and (track_overlap or individual):
                scope_members = {item: self._focus.catalog.members(item) or frozenset()
                                 for item in setting.excluded}
                covered = frozenset().union(*scope_members.values())
                paused_members_all = individual | covered
            other = covered or frozenset()
            if track_overlap and is_paused:
                other = frozenset().union(*(ids for key, ids in scope_members.items() if key != scope))
            overlap = bool(members and not members.isdisjoint(other))
            if not is_paused and resolves and (individual or (track_overlap and other)):
                targets = members if track_overlap else self._focus.catalog.members(scope)
                if targets and targets <= paused_members_all:
                    is_paused = True
            if not is_focused and not is_paused and not resolves:
                models.append(None)
                continue
            caption = CANCEL_FOCUS if is_focused else (SET_FOCUS if resolves else "")
            lines = (FOCUS_SET_TEXT, SCOPE_TEXT) if is_focused else ()
            if is_focused and is_paused:
                lines = (FOCUS_PAUSED_TEXT,)
            pause_target = None
            pending = unconfirmed = False
            if is_focused and setting is not None and scope.kind == "node":
                catalog = self._focus.catalog
                check = getattr(catalog, "unconfirmed_core_section", None)
                unconfirmed = setting.only and callable(check) and check(scope) is True
                compare = getattr(catalog, "preserved_counts", None)
                saved = compare(scope) if callable(compare) else None
                pending = setting.only and saved is None and self._pending_strict_scope(scope)
                reselect = "想按当前分组复习，请取消重点后重新选择。"
                if unconfirmed:
                    lines = ("无法确认原小节成员。「只做范围内」生效时，没有普通复习题。", reselect)
                    pause_target = "当前分组"
                elif pending:
                    lines = ("原名单尚未同步。「只做范围内」生效时，普通复习仍按原名单。",
                             "已移出的题目仍可能出现。", reselect)
                    pause_target = "当前分组"
                elif saved is not None and saved[1]:
                    lines = ("原重点与当前分组不同。"
                             + ("「只做范围内」生效时，普通复习按原名单安排。" if setting.only
                                else "普通复习优先安排原重点。"), reselect)
                    pause_target = "原名单中可用的内容"
            if pause_target:
                if not is_paused:
                    action = f"暂停只对{pause_target}生效。"
                elif overlap:
                    action = f"已暂停{pause_target}。"
                else:
                    action = f"已暂停{pause_target}，恢复复习也只针对这些内容。"
                lines = (lines[0], action, *lines[1:])
            if paused_set is None:
                models.append(FocusButtonModel(scope, is_focused, caption, lines))
                continue
            # Unit and section pauses expand into individual members. An empty
            # expansion is a no-op, but a stored scope can always be restored.
            empty_group = group and not is_paused and not members
            if empty_group:
                if is_focused:
                    lines = lines[:1] if pending or unconfirmed else ("已保留学习重点。",)
                reason = "当前分组暂无可暂停的内容。" if pending or unconfirmed else "这份名单中暂无可暂停的内容。"
                models.append(FocusButtonModel(
                    scope, is_focused, caption, lines, paused=False, can_pause=False,
                    pause_lines=(reason,)
                    + (("如需使用当前分组，请取消重点后重新选择。",) if is_focused else ()),
                ))
                continue
            warning = ""
            if not is_paused:
                if group:
                    count, warning = _member_capacity(members, paused_members_all, len(individual))
                    if not count:
                        warning = "当前分组暂无可暂停的内容。"
                elif at_limit:
                    warning = _SCOPE_LIMIT
            can_pause = not warning
            paused_note = ("学习记录和到期时间不变。" + PAUSE_EXCEPTIONS
                           if pause_target else SCOPE_PAUSED_TEXT)
            pause_lines = ((paused_note,) if is_paused
                           else ((warning,) if warning else ()))
            pause_caption = RESTORE_SCOPE if is_paused else PAUSE_SCOPE
            if library and scope not in paused_set and members and not members.isdisjoint(individual):
                if is_paused and not overlap:
                    pause_lines = ("本库内容已全部单独暂停。", *pause_lines)
                elif not is_paused:
                    detail = "部分内容已单独暂停。" + ("点「暂不复习」将暂停整库。" if can_pause and not overlap else "")
                    pause_lines = (detail, *pause_lines)
            if overlap:
                all_covered = members <= other
                if all_covered:
                    note = "其他范围已暂停这里的全部内容。"
                elif scope in paused_set:
                    note = "取消本项暂停后，部分内容仍随其他范围暂停。"
                elif is_paused:
                    note = "这里只能恢复单独暂停的内容。其余内容仍随其他范围暂停。"
                else:
                    note = "部分内容已随其他范围暂停。" + ("这里只会暂停剩余内容。" if can_pause else "")
                if library and not is_paused:
                    note = "部分内容已随其他范围暂停。" + ("点「暂不复习」将暂停整库。" if can_pause else "")
                guide = "要解除其他范围的暂停，请到「学习重点」的「暂不复习」列表恢复相应范围。"
                if kind == "stage" or library:
                    if paused_titles is None:
                        paused_titles = self._paused_titles(scope_members)
                    sources = "、".join(
                        f"「{paused_titles[key]}」"
                        for key, ids in scope_members.items() if key != scope and not members.isdisjoint(ids)
                    )
                    if all_covered and scope in paused_set:
                        subject = "本库" if library else "本阶段"
                        note = f"取消本项暂停后，{subject}全部内容仍随其他范围暂停。"
                    guide = f"请到「学习重点」的「暂不复习」列表恢复{sources}。"
                if all_covered and scope not in paused_set:
                    models.append(FocusButtonModel(
                        scope, is_focused, caption, lines, paused=True, can_pause=False,
                        pause_lines=(note, guide, paused_note),
                    ))
                    continue
                pause_lines = (note, guide, *pause_lines)
                if is_paused:
                    pause_caption = "取消本项暂停" if scope in paused_set else "恢复单独暂停的内容"
            models.append(FocusButtonModel(
                scope, is_focused, caption, lines,
                paused=is_paused,
                pause_caption=pause_caption,
                pause_lines=pause_lines,
                can_pause=can_pause,
            ))
        return tuple(models)

    def continue_prompt(self, route: RouteFacts, *, no_new_content: bool,
                        route_id: str | None = None) -> SectionNote | None:
        """The section prompt before the first "继续学习" of this launch, or None.

        None once it was shown (prompted_continue), unless the orientation is
        breadth, or when there is new content or no next section. Reads the
        orientation only while the prompt is still possible. The caller
        passes the facts of its last home refresh (the press is on that page).
        """
        if not self._launch.may_prompt_continue():
            return None
        if self._preferences.chosen_orientation() is not Orientation.BREADTH:
            return None
        return self._note(route, no_new_content, route_id)

    def prompted_continue(self) -> None:
        """Record that the first-continue prompt was shown in this launch."""
        self._launch.prompted_continue()

    def end_note(self, route: RouteFacts, *, route_id: str | None = None) -> SectionNote | None:
        """Section note on the end page ("本次学习已保存"): the route's next section first, under breadth only.

        The caller shows that page only when nothing at all could be
        dispatched, so there is no new content by construction. One settings
        read; no launch memory (the end page may say it every time).
        """
        if self._preferences.chosen_orientation() is not Orientation.BREADTH:
            return None
        return self._note(route, True, route_id)

    def section_note_allowed(self, route_id: str | None, section_id: str, *, now: datetime | None = None) -> bool:
        """Read section eligibility again at activation, without touching the sitting or lifting the filter.

        Only the current section can tell us what a whole-section add would contain.
        A retained focus may point at the very same node ID with different members.
        """
        if self._filter is None or self._focus is None:
            return True
        if now is None and self._clock is not None:
            now = self._clock()
        if not self._filter.only_acts(now):
            return True
        allowed = self._filter.only_members()
        if not allowed or not route_id or not section_id:
            return False
        catalog = self._focus.catalog
        snapshot = getattr(catalog, "node_snapshot", None)
        live = snapshot(FocusScope.node(route_id, section_id)) if callable(snapshot) else None
        if not live or live.get("kind") != "section":
            return False
        members = live.get("members")
        if not members or not allowed.issuperset(members):
            return False
        # A retained group may have no eligible whole section left. Its selector
        # also screens optional sections and new reference entries.
        scope = self._focus.focus().scope
        preserved = getattr(catalog, "preserves_node_members", None)
        if scope is not None and scope.kind == "node" and callable(preserved) and preserved(scope):
            next_section = catalog.next_section(scope)
            return (next_section is not None and next_section.route_id == route_id
                    and next_section.section_id == section_id)
        return True

    def _note(self, route: RouteFacts, no_new_content: bool, route_id: str | None,
              now: datetime | None = None) -> SectionNote | None:
        """Prefer the focus section, then a permitted suggestion or route section."""
        if not no_new_content:
            return None
        scoped = self._scope_section()
        if scoped is not None:
            if self.section_note_allowed(scoped.route_id, scoped.section_id, now=now):
                return SectionNote(scoped.section_id, scoped.title, route_id=scoped.route_id)
            return None
        if (route.suggested_section_id is not None
                and self.section_note_allowed(route_id, route.suggested_section_id, now=now)):
            # The two-line view: the suggested line's section, marked (study_lines.suggest).
            return SectionNote(route.suggested_section_id, route.suggested_section_title or "",
                               mark=route.suggested_mark, reason=route.suggested_reason)
        if route.next_section_id is None or not self.section_note_allowed(route_id, route.next_section_id, now=now):
            return None
        return SectionNote(route.next_section_id, route.next_section_title or "")

    def _scope_section(self):
        """The focus scope's next section not yet added (a route or node scope that resolves), else None."""
        if self._focus is None:
            return None
        scope = self._focus.focus().scope
        if scope is None or scope.kind not in {"route", "node"}:
            return None
        return self._focus.catalog.next_section(scope)

    @staticmethod
    def _route_part(route: RouteFacts) -> str:
        return f"路线：第 {route.position}／{route.total} 小节" if route.total > 0 else "路线：没有小节"

    def _progress_line(self, route: RouteFacts, lessons: int | None) -> str | None:
        """The progress line; ``lessons`` None leaves out the 7-day part (the window cannot say it)."""
        parts = ([self._route_part(route)] if route.total > 0 else []) + (
            [f"近 {DAYS} 天新学 {lessons} 课"] if lessons is not None else [])
        return " · ".join(parts) or None

    # -------------------------------------------------------------------

    def progress_model(self, route: RouteFacts, *, backlog: CourseBacklog) -> ProgressModel:
        """"时间与进度" for the records page (any orientation); every shown text composed here.

        The backlog carries the instant of the course dispatch read.
        The 7 days are read in full
        (StoreEventSource.period), exact however many answers they hold.
        The pass rates look at the latest PASS_RATE_REVIEWS reviews among the
        latest PASS_RATE_REACH rows of each log (a bounded read).
        """
        now = backlog.now
        days = self.study_days(now)
        activity = self._events.period(now, now - _PERIOD_REACH, days)
        spent = {day: {Unit.NEW: 0.0, Unit.COURSE: 0.0, Unit.KANA: 0.0} for day in days}
        # The same charges rules/clock.day_usage sums, computed once for the 7 days.
        for event, seconds in charges(activity.events):
            if event.day in spent:
                spent[event.day][event.unit] += seconds
        day_rows = tuple(_day_minutes(day, *(minutes(spent[day][unit]) for unit in (Unit.NEW, Unit.COURSE, Unit.KANA)),
                                      total=minutes(sum(spent[day].values())))
                         for day in days)
        lessons, kana = len(activity.learned.lessons), len(activity.learned.kana)
        # the course time of each study line on the 7 days (new content and course review).
        line_usage = period_usage(activity.events, days)
        word, grammar = minutes(line_usage.word), minutes(line_usage.grammar)
        lines_line = f"课程用时 · 近 {len(days)} 天：词汇 {word} 分 · 语法 {grammar} 分" if word or grammar else ""
        # The course answers the clock charges to 课程复习 (the events of the home page's 课程复习 minutes): today's
        # count for the course review line, and whether the period holds any at all.
        course = [event.day for event in activity.events if event.unit is Unit.COURSE]
        answered = (course.count(days[-1]), bool(course))
        return ProgressModel(
            days=day_rows, new_lessons=lessons, new_kana=kana,
            route_position=route.position, route_total=route.total, route_line=self._route_part(route),
            route_completed=route.completed,
            learned_line=f"近 {DAYS} 天新学 {lessons} 课 · 新假名 {kana} 个",
            reviews=(self._course_figures(backlog, answered), *self._kana_figures(now)),
            days_heading=f"近 {len(days)} 天每天用时（分钟）", lines_line=lines_line)

    def _course_figures(self, backlog: CourseBacklog,
                        answered: tuple[int, bool] = (0, False)) -> ReviewFigures:
        """``answered``: (today's course answers charged to 课程复习, whether the 7 days hold any)."""
        wait = None if backlog.earliest is None else backlog.now - backlog.earliest
        rate, reviews = _pass(self._store.queries.latest_review_ratings(True, PASS_RATE_REVIEWS,
                                                                        reach=PASS_RATE_REACH))
        today, recent = answered
        # 还没有复习记录 only when the learner has answered no course check: none the clock charges to 课程复习 in
        # the period read, and no formal course review among the latest log rows.
        return _figures(COURSE_REVIEW_TITLE, None, backlog.reviews, wait, rate, reviews,
                        first_checks=backlog.first_checks, feedback=backlog.feedback,
                        answered_today=today, answered_before=bool(recent or reviews))

    def _kana_figures(self, now: datetime) -> list[ReviewFigures]:
        direction_of = {kind: direction for direction, kinds in KANA_DIRECTION_KINDS.items() for kind in kinds}
        dues: dict[KanaDirection, list[datetime]] = {direction: [] for direction in KanaDirection}
        for card in self._store.get_due(now=now):
            direction = direction_of.get(card["skill"])
            if direction is not None:
                dues[direction].append(datetime.fromisoformat(card["due_at_utc"]))
        figures = []
        for direction in KanaDirection:
            rate, reviews = _pass(self._store.queries.latest_review_ratings(
                False, PASS_RATE_REVIEWS, KANA_DIRECTION_KINDS[direction], reach=PASS_RATE_REACH))
            # 还没有复习记录 only for a direction without any review: one whose reviews all lie before the latest
            # rows read shows its due count without a pass rate (as the course line; one more read, only then).
            before = rate is None and self._store.queries.kana_review_exists(KANA_DIRECTION_KINDS[direction])
            figures.append(_figures(DIRECTION_TITLES[direction], direction, len(dues[direction]),
                                    now - min(dues[direction]) if dues[direction] else None,
                                    rate, reviews, answered_before=before))
        return figures


def _unique_titles(choices: Iterable[tuple[FocusScope, str]]) -> tuple[ScopeOption, ...]:
    """Scope options with unique titles, so a page may map a shown title back to its scope.

    A title shown more than once (or equal to 不设范围) carries its kind; one
    still repeated after that gets a running number from the second on, e.g.
    （内容库）, （内容库 2）. The titles are never equal to 不设范围 or to each other.
    """
    choices = list(choices)
    counts: dict[str, int] = {}
    for _, title in choices:
        counts[title] = counts.get(title, 0) + 1
    kept = {title for title, count in counts.items() if count == 1 and title != NO_SCOPE_TITLE}
    taken, options = {NO_SCOPE_TITLE}, []
    for scope, title in choices:
        if title in kept:
            shown = title
        else:
            kind, number = SCOPE_KIND_TITLES[scope.kind], 1
            shown = f"{title}（{kind}）"
            while shown in taken or shown in kept:
                number += 1
                shown = f"{title}（{kind} {number}）"
        taken.add(shown)
        options.append(ScopeOption(scope, shown))
    return tuple(options)


def _day_minutes(day: str, new: int, course: int, kana: int, *, total: int | None = None) -> DayMinutes:
    """One day's minutes with its shown line ("MM-DD  新内容 … · 课程复习 … · 假名练习 …")."""
    return DayMinutes(day, new, course, kana, f"{day[5:]}  新内容 {new} · 课程复习 {course} · 假名练习 {kana}", total)


def review_line(title: str, due: int, wait: timedelta | None, pass_percent: int | None, reviews: int, *,
                first_checks: int = 0, feedback: int = 0,
                answered_today: int | None = None, answered_before: bool = False) -> str:
    """The review line: due count, longest overdue, and the pass rate with its basis.

    ``answered_today`` (the course line; None for a kana direction): today's answers the clock charges to 课程复习,
    shown as 「今日已答 N 题」 whenever the learner has answered a course check (today, or ``answered_before``);
    还没有复习记录 then stands only for a learner who has answered none. A kana direction: ``answered_before``
    means it has reviews, all before the latest rows read: no pass rate and no 还没有复习记录."""
    parts = [f"{title}：到期未答 {due} 题"]
    if wait is not None:
        minutes_due = int(wait.total_seconds() // 60)
        if wait.days > 0:
            parts.append(f"最久逾期 {wait.days} 天")
        elif minutes_due >= 60:
            parts.append(f"最久已等 {minutes_due // 60} 小时")
        elif minutes_due > 0:
            parts.append(f"最久已等 {minutes_due} 分钟")
        else:
            parts.append("刚到期")
    if feedback:
        parts.append(f"已答待确认 {feedback} 题")
    if first_checks:
        parts.append(f"初练可答 {first_checks} 题")
    if answered_today is not None and (answered_today or answered_before):
        parts.append(ANSWERED_TODAY_TEXT.format(count=answered_today))
        if pass_percent is None:
            return " · ".join(parts)
    if pass_percent is None:
        if not answered_before:
            parts.append(NO_REVIEWS_TEXT)
    elif reviews >= PASS_RATE_REVIEWS:
        parts.append(f"最近 {PASS_RATE_REVIEWS} 次通过 {pass_percent}%")
    else:
        parts.append(f"通过 {pass_percent}%（共 {reviews} 次）")
    return " · ".join(parts)


def _figures(title: str, direction: KanaDirection | None, due: int, wait: timedelta | None,
             pass_percent: int | None, reviews: int, *, answered_today: int | None = None,
             answered_before: bool = False, first_checks: int = 0, feedback: int = 0) -> ReviewFigures:
    overdue = None if wait is None else max(0, wait.days)
    return ReviewFigures(title, direction, due, overdue, pass_percent, reviews,
                         review_line(title, due, wait, pass_percent, reviews, answered_today=answered_today,
                                     first_checks=first_checks, feedback=feedback,
                                     answered_before=answered_before),
                         answered_today)
