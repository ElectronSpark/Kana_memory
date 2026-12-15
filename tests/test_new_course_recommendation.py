from copy import deepcopy
from types import SimpleNamespace

import pytest

from kanamemory import study_path_catalog
from kanamemory.admission.assembly import StoreAdmission
from kanamemory.admission.model import AddInputs
from kanamemory.arrangement.model import Focus, FocusScope, ReviewFilterSetting
from kanamemory.arrangement.services.preferences import ArrangementPreferences
from kanamemory.content import ContentRepository
from kanamemory.continue_runtime import route_end_view
from kanamemory.domain import StudyStore
from kanamemory.home.model import HomeAction, HomeActionKind
from kanamemory.home_runtime import run_action
from kanamemory.learning_store import LearningStore
from kanamemory.new_course_recommendation import near_frontier
from kanamemory.study_path import StudyPathService
from kanamemory.study_path_runtime import StudyPathRuntimeMixin
from kanamemory.study_routes import CORE_ROUTE_ID
from support.learning_practice_policy_support import raw
from support.study_path_service_support import CONTENT, lesson


WORD = "word:recommendation:base"
OPTIONAL = "word:recommendation:extra"
BLOCKED = "grammar:recommendation:blocked"
GRAMMAR = "grammar:recommendation:ready"
SIBLING = "grammar:recommendation:sibling"
KINDS = ("grammar_meaning",)


@pytest.fixture
def course_path(tmp_path, monkeypatch, request):
    def item(cid, rows=(), *, depends=()):
        valid = {**lesson(cid, depends), "title": cid.rsplit(":", 1)[1], "abilities": ["understanding"]}
        if cid.startswith("word:"):
            valid["family"] = "word"
            valid["abilities"] = ["meaning"]
            return valid
        valid["question_templates"] = {"grammar_meaning": list(rows)}
        return valid

    low_words = [raw(name) for name in ("window", "door", "light")]
    items = [item(WORD), item(OPTIONAL), item(BLOCKED, low_words, depends=(WORD,)),
             item(GRAMMAR, [*low_words, raw("shop", background=[OPTIONAL]),
                            raw("door", background=[OPTIONAL]), raw("school", background=[OPTIONAL])]),
             item(SIBLING, low_words)]

    def section(sid, *members):
        lookup = {row["id"]: row for row in items}
        return {"id": sid, "title": sid, "stage_id": "stage:test", "stage_title": "测试阶段",
                "unit_id": "unit:test", "unit_title": "测试单元", "depends_on": [], "optional": False,
                "entries": [{"id": cid, "kind": "learning", "content_id": cid,
                             "family": lookup[cid]["family"], "title": lookup[cid]["title"]} for cid in members]}

    sections = [section("section:word", WORD), section("section:early", BLOCKED, GRAMMAR, SIBLING),
                section("section:extra", OPTIONAL)]
    if getattr(request, "param", None) == "optional":
        sections[-1]["optional"] = True
    tree = {"version": "test-recommendation", "stages": [{"id": "stage:test", "title": "测试阶段",
            "units": [{"id": "unit:test", "title": "测试单元", "sections": sections}]}]}
    monkeypatch.setattr(study_path_catalog, "build_study_path", lambda *a, **kw: deepcopy(tree))
    with ContentRepository(CONTENT) as repo, StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        learning = LearningStore(store)
        paths = StudyPathService(repo, store, learning, catalogue=items)
        admission = StoreAdmission.for_store(store, learning, paths=lambda: paths, repository=lambda: repo,
                                             inputs=lambda _pending: AddInputs(KINDS, (), False, False)).service
        yield ArrangementPreferences(store), paths, admission, learning


@pytest.mark.parametrize("extra", [(), ("section:extra",)])
def test_native_quick_add_previews_only_requested_sections_and_real_prerequisites(course_path, extra):
    from kanamemory import study_path_view_runtime
    from kanamemory.study_path_ui import StudyPathUIMixin

    _, paths, admission, learning = course_path
    shown = []
    app = SimpleNamespace(study_path_service=lambda: paths, alert=pytest.fail,
                          show_study_path_add=lambda **options: shown.append(admission.open(**options)))
    before = paths._state()
    StudyPathUIMixin._add_study_sections(app, iter(("section:early", *extra)))
    assert not study_path_view_runtime.is_adding(app)
    assert not learning.queries.course_ids() and paths._state() == before
    [(session, model)] = shown
    selected = {BLOCKED, GRAMMAR, SIBLING}
    if extra:
        selected.add(OPTIONAL)
    assert model.plan.can_submit and not model.recommendation
    assert set(session.selection.selected_entry_ids) == selected
    assert session.plan["prerequisite_entry_ids"] == [WORD]
    assert model.plan.summary.startswith(f"待加入 {len(selected)+1} 项（勾选 {len(selected)} 项、必要前置 1 项）")
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == selected | {WORD}


def test_quick_add_does_not_pull_in_siblings_through_section_dependencies(course_path):
    _, paths, admission, learning = course_path
    view = paths._route_view(CORE_ROUTE_ID)
    view.by_id["section:early"]["depends_on"] = ["section:word", "section:extra"]
    # Even with the required word already added, a section edge could add an unrelated word.
    assert paths.add_sections("section:word", preview_if_expanded=True)["added_sections"] == ["section:word"]
    before = paths._state()
    assert paths.add_sections("section:early", start_learning=True, preview_if_expanded=True) is None
    assert paths._state() == before and set(learning.queries.course_ids()) == {WORD}
    session, _ = admission.open(selection_key=("section", "section:early"))
    assert not session.plan["prerequisite_entry_ids"]
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {WORD, GRAMMAR, BLOCKED, SIBLING}


@pytest.mark.parametrize("support", ["stem_gloss", "early_rules", "fallback", "relaxed"])
def test_supported_candidates_do_not_count_as_ready(course_path, monkeypatch, support):
    from kanamemory import learning_practice_policy as policy
    prefs, paths, _, _ = course_path
    prefs.set_grammar_first(True)

    def supported_only(item, kinds, *, admit, **_kwargs):
        for index in range(4):
            descriptor = {"kind": "grammar_meaning", "variant": index, "fingerprint": str(index),
                          support: 2 if support == "relaxed" else True}
            if admit(descriptor, {}):
                yield descriptor

    monkeypatch.setattr(policy, "practice_candidates", supported_only)
    assert paths.recommend_new(paths.overview(), kinds=lambda: KINDS) is None


def test_opt_in_probes_exactly_one_lesson_and_counts_distinct_optional_tasks(course_path):
    prefs, paths, admission, learning = course_path
    assert paths.recommend_new(paths.overview(), kinds=lambda: pytest.fail("read disabled kinds")) is None
    assert paths.plan_next()[0]["id"] == "section:word"
    prefs.set_grammar_first(True)
    recommendation = paths.recommend_new(paths.overview(), kinds=lambda: KINDS)
    assert recommendation.entry_id == GRAMMAR  # the earlier grammar lesson still has a hard prerequisite
    assert recommendation.ready_questions == 3
    assert [(word.entry_id, word.more_questions) for word in recommendation.optional_words] == [(OPTIONAL, 2)]
    assert paths.recommend_new(paths.overview(), kinds=lambda: ()) is None
    session, model = admission.open()
    assert model.recommendation == recommendation
    assert not session.selection.selected_entry_ids
    assert not model.plan.lines.suggestion
    delta = admission.select_recommendation(session, recommendation.entry_id)
    assert delta.plan.can_submit
    assert session.plan["entry_ids"] == [GRAMMAR]
    result = admission.submit(session, expanded=())
    assert result.ok, result
    assert set(learning.queries.course_ids()) == {GRAMMAR}


def test_another_course_from_a_gap_keeps_other_ticks_and_rechecks_before_selection(course_path):
    prefs, _, admission, learning = course_path
    prefs.set_grammar_first(True)
    session, model = admission.open()
    assert model.recommendation.entry_id == GRAMMAR
    assert admission.select_entries(session, [OPTIONAL]).plan.can_submit
    prefs.set_grammar_first(False)
    assert admission.select_recommendation(session, GRAMMAR).rejection
    assert session.selection.selected_entry_ids == [OPTIONAL]
    prefs.set_grammar_first(True)
    admission.refresh(session, expanded=())
    assert admission.select_recommendation(session, GRAMMAR).plan.can_submit
    assert set(session.selection.selected_entry_ids) == {OPTIONAL, GRAMMAR}
    assert not learning.queries.course_ids()


def test_understanding_recommendation_does_not_imply_application_is_available(course_path, monkeypatch):
    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    item = paths.items[GRAMMAR]
    monkeypatch.setitem(item, "abilities", ["understanding", "application"])
    monkeypatch.setitem(item["question_templates"], "grammar_cloze", [raw("c"), raw("d", background=[OPTIONAL])])
    proposal = paths.recommend_new(paths.overview(), kinds=lambda: KINDS)
    assert proposal.application_questions == 0 and "可先练理解" in proposal.summary
    mixed = paths.recommend_new(paths.overview(), kinds=lambda: (*KINDS, "grammar_cloze"))
    assert mixed.application_questions == 1 and "另有 1 道应用题" in mixed.summary
    assert mixed.non_typing_applications == 1 and "都无需键入" in mixed.summary
    assert mixed.optional_words[0].label == "选补 extra（多 2 道理解题、1 道应用题）"
    assert mixed.optional_words[0].action_label == "学会后预计多练选义 2 题、点选 1 题"
    assert "键入" not in proposal.summary
    session, model = admission.open(recommendation_id=proposal.entry_id)
    assert model.recommendation == proposal
    assert session.plan["entry_ids"] == [GRAMMAR]
    assert not learning.queries.course_ids()
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {GRAMMAR}


def test_optional_application_gains_require_only_one_word_and_a_usable_control(course_path, monkeypatch):
    from kanamemory.answer_input import COURSE_NON_TYPING
    prefs, paths, _, learning = course_path
    prefs.set_grammar_first(True)
    item = paths.items[GRAMMAR]
    monkeypatch.setitem(item, "abilities", ["understanding", "application"])
    choice = raw("new", background=[WORD])
    monkeypatch.setitem(item["question_templates"], "grammar_cloze", [
        choice, deepcopy(choice), raw("typed", mode="text", scaffold="retrieval", family="produce", background=[WORD]),
        raw("two", background=[OPTIONAL, WORD])])
    def proposal():
        return paths.recommend_new(paths.overview(), kinds=lambda: (*KINDS, "grammar_cloze"))
    both = proposal()
    assert both.application_questions == 0
    assert [(w.entry_id, w.more_questions, w.more_applications) for w in both.optional_words] == [
        (WORD, 0, 2), (OPTIONAL, 2, 0)]
    assert dict(both.optional_words[0].actions) == {"点选": 1, "键入": 1}
    assert both.optional_words[1].actions == (("选义", 2),)
    learning.store.set_setting(COURSE_NON_TYPING, True)
    assert [w.label for w in proposal().optional_words] == ["选补 extra（多 2 道理解题）", "选补 base（多 1 道应用题）"]
    assert proposal().optional_words[1].actions == (("点选", 1),)
    assert not learning.queries.course_ids()


def test_add_page_workload_counts_only_usable_variants_of_a_mixed_kind(course_path, monkeypatch):
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory import learning_questions

    _, paths, _, learning = course_path
    item = paths.items[GRAMMAR]
    monkeypatch.setitem(item, "abilities", ["understanding", "application"])
    kind = "grammar_cloze"
    typed = raw("typed", mode="text", scaffold="retrieval", family="produce")
    monkeypatch.setitem(item["question_templates"], kind, [typed])
    admission = StoreAdmission.for_store(
        learning.store, learning, paths=lambda: paths, repository=lambda: paths.repo,
        inputs=lambda _: AddInputs((*KINDS, kind), (), False, False)).service
    session, _ = admission.open()
    learning.store.set_setting(COURSE_NON_TYPING, True)
    assert admission.select_entries(session, [GRAMMAR]).plan.workload["new_direction_count"] == 1
    def count():
        return admission.refresh(session, expanded=()).plan.workload["new_direction_count"]
    item["question_templates"][kind].extend([raw("choice"), raw("other")])
    assert count() == 2
    monkeypatch.setattr(learning_questions, "retired_practice_variants", lambda *_: {(kind, 1), (kind, 2)})
    assert count() == 1
    learning.store.set_setting(COURSE_NON_TYPING, False)
    assert count() == 2
    assert not learning.queries.course_ids()


def test_selection_identifies_lessons_with_no_practice_without_enabling_or_adding_them(course_path):
    _, paths, _, learning = course_path
    enabled = list(KINDS)
    admission = StoreAdmission.for_store(
        learning.store, learning, paths=lambda: paths, repository=lambda: paths.repo,
        inputs=lambda _: AddInputs(tuple(enabled), (), False, False)).service
    session, _ = admission.open()
    grammar = admission.select_entries(session, [GRAMMAR]).plan
    assert "没有可练" not in grammar.workload_text
    mixed = admission.select_entries(session, [OPTIONAL]).plan
    assert mixed.workload["new_direction_count"] == 1
    assert "有 1 门课当前没有可练的题" in mixed.workload_text
    enabled.clear()
    off = admission.refresh(session, expanded=()).plan
    assert "有 2 门课当前没有可练的题" in off.workload_text and "先看讲解" in off.workload_text
    assert "0 个复习方向" not in off.workload_text
    assert set(session.plan["entry_ids"]) == {GRAMMAR, OPTIONAL}
    admission.clear(session)
    assert not session.selection.selected_entry_ids and not learning.queries.course_ids()


def test_recommendation_counts_controls_within_the_same_kind_and_ignores_unmet_background(course_path, monkeypatch):
    prefs, paths, _, learning = course_path
    prefs.set_grammar_first(True)
    item = paths.items[GRAMMAR]
    monkeypatch.setitem(item, "abilities", ["understanding", "application"])
    typed = raw("typed", mode="text", scaffold="retrieval", family="produce")
    mixed = [typed, raw("choice"), raw("choice"), raw("hidden", background=[OPTIONAL])]
    monkeypatch.setitem(item["question_templates"], "grammar_cloze", mixed)
    def kinds():
        return (*KINDS, "grammar_cloze")
    proposal = paths.recommend_new(paths.overview(), kinds=kinds)
    assert (proposal.application_questions, proposal.non_typing_applications) == (2, 1)
    assert "其中 1 道无需键入" in proposal.summary
    from kanamemory.answer_input import COURSE_NON_TYPING
    learning.store.set_setting(COURSE_NON_TYPING, True)
    filtered = paths.recommend_new(paths.overview(), kinds=kinds)
    assert (filtered.application_questions, filtered.non_typing_applications) == (1, 1)
    learning.store.set_setting(COURSE_NON_TYPING, False)
    monkeypatch.setitem(item["question_templates"], "grammar_cloze", [typed])
    proposal = paths.recommend_new(paths.overview(), kinds=kinds)
    assert proposal.application_questions == 1 and "都需键入" in proposal.summary
    assert not learning.queries.course_ids()


def test_unfinished_optional_course_stays_separate_from_ready_words_and_new_selections(course_path):
    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    session, _ = admission.open()
    admission.select_entries(session, [OPTIONAL])
    assert admission.submit(session, expanded=()).ok
    current = paths.recommend_new(paths.overview(), kinds=lambda: KINDS)
    assert current.ready_questions == 3 and not current.background and not current.review_words
    assert not current.optional_words
    assert [(w.entry_id, w.more_questions) for w in current.pending_words] == [(OPTIONAL, 2)]
    paused = paths.recommend_new(paths.overview(), kinds=lambda: KINDS, paused_members=lambda: (OPTIONAL,))
    assert not paused.pending_words and paused.ready_questions == 3
    session, _ = admission.open(recommendation_id=GRAMMAR)
    assert admission.select_optional_word(session, OPTIONAL).rejection
    assert session.plan["entry_ids"] == [GRAMMAR]
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {OPTIONAL, GRAMMAR}


def test_background_recall_requires_an_enrolled_taught_word_without_pending_questions(course_path):
    from support.learning_store_fixtures import START, ready, question
    from kanamemory.new_course_recommendation import background_recall

    _, paths, _, learning = course_path
    source = dict(paths.items[OPTIONAL], title="切符", reading="きっぷ", meaning="车票",
                  abilities=["understanding", "reading"])
    missing = ("词义", "读音")
    assert not background_recall(learning, source, "切符", missing)
    learning.enroll(source, now=START)
    assert not background_recall(learning, source, "切符", missing)
    when = ready(learning, OPTIONAL)
    before = learning.store.read_revision()
    assert background_recall(learning, source, "切符", missing) == (("读音", "きっぷ"), ("词义", "车票"))
    assert background_recall(learning, source, "切符", ("词义",)) == (("词义", "车票"),)
    assert not background_recall(learning, source, "切符 · きっぷ", ("读音",))
    assert not background_recall(learning, dict(source, revision="later"), "切符", missing)
    assert learning.store.read_revision() == before
    q = question(OPTIONAL, family="word", kind="vocab_meaning", prompt="切符",
                 choices=["车票", "信"], answer="车票", revision=source["revision"])
    learning.append_questions(q, now=when)
    assert not background_recall(learning, source, "切符", missing)


def test_background_summary_is_about_direct_questions_and_never_changes_admission(course_path, monkeypatch):
    from kanamemory.study_lines import BackgroundAnswers
    prefs, paths, _, learning = course_path
    prefs.set_grammar_first(True)
    item = paths.items[GRAMMAR]
    monkeypatch.setitem(item, "abilities", ["understanding", "application"])
    monkeypatch.setitem(item["question_templates"], "grammar_cloze", [
        raw("tap", background=[OPTIONAL]), raw("second", background=[OPTIONAL]),
        raw("hidden", background=["word:unknown"])])
    monkeypatch.setattr("kanamemory.course_planning.known_ids", lambda _: frozenset([OPTIONAL]))
    def proposal(*more):
        return paths.recommend_new(paths.overview(), kinds=lambda: (*KINDS, *more))
    initial = proposal("grammar_cloze")
    assert initial.background == BackgroundAnswers(1, 0, 0, 0)
    # The same door stimulus already has a version without this background word.
    assert [w.label for w in initial.review_words] == ["extra · 可复习词义和读音 · 涉及 4 题"]
    assert not initial.pending_words
    monkeypatch.setattr(type(learning.queries), "word_background_answers", lambda *_: {OPTIONAL: {"reading"}})
    assert proposal().review_words[0].missing == ("词义",)
    assert not paths.recommend_new(paths.overview(), kinds=lambda: KINDS,
                                   paused_members=lambda: (OPTIONAL,)).review_words
    assert "最近一次正式作答" in initial.background.label
    assert initial.ready_questions == 5 and initial.application_questions == 2
    def evidence(self, words):
        assert words == {OPTIONAL}
        return {OPTIONAL: {"reading", "understanding"}}
    monkeypatch.setattr(type(learning.queries), "word_background_answers", evidence)
    after = proposal("grammar_cloze")
    assert after.background == BackgroundAnswers(1, 1, 1, 1)
    assert not after.review_words
    assert after.ready_questions == initial.ready_questions and after.summary == initial.summary
    assert not learning.queries.course_ids()


def test_home_action_previews_exact_lesson_and_requires_save(course_path):
    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    recommendation = paths.recommend_new(paths.overview(), kinds=lambda: KINDS)
    app = SimpleNamespace(show_study_path_add=lambda _widget, **kwargs: admission.open(**kwargs))
    action = HomeAction(HomeActionKind.PREVIEW_RECOMMENDATION, recommendation_id=recommendation.entry_id)
    session, model = run_action(app, action, open_word_drill=lambda: pytest.fail("opened spelling"))
    assert model.recommendation == recommendation
    assert session.plan["entry_ids"] == [GRAMMAR]
    assert not learning.queries.course_ids()


@pytest.mark.parametrize("course_path", ["optional"], indirect=True)
def test_line_offer_can_be_withdrawn_under_a_grammar_filter_without_losing_the_plan(course_path):
    _, _, admission, learning = course_path
    session, _ = admission.open()
    delta = admission.select_entries(session, (GRAMMAR, OPTIONAL))
    assert delta.plan.lines.selected_words == ((OPTIONAL, "extra"),)
    session.line_filter = "grammar"
    assert admission.unselect_supplement(session, GRAMMAR).rejection
    delta = admission.unselect_supplement(session, OPTIONAL)
    assert not delta.rejection and not delta.plan.lines.selected_words
    assert admission.unselect_supplement(session, OPTIONAL).rejection
    assert session.plan["entry_ids"] == [GRAMMAR] and not learning.queries.course_ids()
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {GRAMMAR}


def test_undo_supplement_leaves_grammar_selected_and_never_changes_enrollment(course_path, monkeypatch):
    from dataclasses import replace

    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    session, _ = admission.open(recommendation_id=GRAMMAR)
    assert not admission.select_optional_word(session, OPTIONAL).rejection
    with monkeypatch.context() as patch:
        updated = replace(session.recommendation, optional_words=())
        patch.setattr(paths, "recommend_new", lambda *args, **kwargs: updated)
        assert admission.select_optional_word(session, OPTIONAL, selected=False).rejection
        assert set(session.plan["entry_ids"]) == {GRAMMAR, OPTIONAL}
    assert not admission.select_optional_word(session, OPTIONAL, selected=False).rejection
    assert admission.select_optional_word(session, OPTIONAL, selected=False).rejection
    assert session.plan["entry_ids"] == [GRAMMAR]
    assert not learning.queries.course_ids()
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {GRAMMAR}


def test_updated_home_recommendation_previews_without_ticking_even_when_id_matches(course_path, monkeypatch):
    from dataclasses import replace

    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    old = paths.recommend_new(paths.overview(), kinds=lambda: KINDS)
    current = replace(old, optional_words=())
    action = HomeAction(HomeActionKind.PREVIEW_RECOMMENDATION, recommendation_id=old.entry_id, recommendation=old)
    app = SimpleNamespace(show_study_path_add=lambda _widget, **kwargs: admission.open(**kwargs))
    session, model = run_action(app, action, open_word_drill=None)
    assert session.plan["entry_ids"] == [GRAMMAR] and not model.recommendation_notice
    with monkeypatch.context() as patch:
        patch.setattr(paths, "recommend_new", lambda *args, **kwargs: current)
        assert admission.select_optional_word(session, OPTIONAL).rejection
        assert session.plan["entry_ids"] == [GRAMMAR]
        stale, updated = run_action(app, action, open_word_drill=None)
        assert updated.recommendation == current and updated.recommendation_notice
        assert not stale.selection.selected_entry_ids
        assert not admission.select_recommendation(stale, GRAMMAR).rejection
        assert stale.plan["entry_ids"] == [GRAMMAR]
    assert admission.select_optional_word(session, WORD).rejection
    assert not admission.select_optional_word(session, OPTIONAL).rejection
    assert set(session.plan["entry_ids"]) == {GRAMMAR, OPTIONAL}
    assert not learning.queries.course_ids()
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {GRAMMAR, OPTIONAL}


@pytest.mark.parametrize("surface", ("lesson", "route"))
def test_native_next_controls_keep_the_shown_offer_until_preview(course_path, monkeypatch, surface):
    from dataclasses import replace
    from kanamemory import learning_ui
    from kanamemory.study_path_ui import StudyPathUIMixin

    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    overview = paths.overview()
    old = paths.recommend_new(overview, kinds=lambda: KINDS)
    assert old.optional_words
    arrangement = SimpleNamespace(review_filter=SimpleNamespace(paused_members=lambda: ()))
    monkeypatch.setattr(StudyPathRuntimeMixin, "study_arrangement", staticmethod(lambda _app: arrangement))
    monkeypatch.setattr(learning_ui.u, "button",
                        lambda text, click, **kw: SimpleNamespace(text=text, click=click))
    monkeypatch.setattr(learning_ui.u, "label", lambda *_a, **_kw: None)
    app = SimpleNamespace(
        study_path_service=lambda: paths, learning_preferences=lambda: {"enabled": KINDS},
        intro_batch_review_hint=lambda: (), show_study_path=lambda: None, continue_study_path=lambda: None,
        show_study_path_add=lambda _widget, **kwargs: admission.open(**kwargs),
    )
    if surface == "lesson":
        controls = learning_ui.LearningUIMixin.learning_next_content_controls(app)
    else:
        controls = StudyPathUIMixin._path_next_controls(app, overview, recommendation=old)
    [button] = [c for c in controls if c and c.text.startswith("预览推荐语法")]
    session, model = button.click(None)
    assert session.plan["entry_ids"] == [GRAMMAR] and not model.recommendation_notice
    updated = replace(old, optional_words=())
    monkeypatch.setattr(paths, "recommend_new", lambda *args, **kwargs: updated)
    stale, model = button.click(None)
    assert model.recommendation == updated and model.recommendation_notice
    assert not stale.selection.selected_entry_ids and not learning.queries.course_ids()


def test_turning_off_trial_never_replaces_an_open_preview(course_path):
    prefs, _, admission, learning = course_path
    prefs.set_grammar_first(True)
    session, _ = admission.open(recommendation_id=GRAMMAR)
    admission.select_entries(session, (OPTIONAL,))
    prefs.set_grammar_first(False)
    model = admission.refresh(session, expanded=())
    assert model.recommendation is None
    assert set(session.selection.selected_entry_ids) == {GRAMMAR, OPTIONAL}
    assert admission.submit(session, expanded=()).outcome == "rejected"
    assert not learning.queries.course_ids()
    stale, model = admission.open(recommendation_id=GRAMMAR)
    assert model.recommendation_notice
    assert not stale.selection.selected_entry_ids


def test_manual_selection_and_order_remain_bound_to_the_preview(course_path):
    prefs, _, admission, learning = course_path
    session, _ = admission.open()
    assert admission.select_next(session, "1").plan.can_submit
    prefs.set_grammar_first(True)
    manual, manual_model = admission.open(selection_key=("section", "section:word"))
    assert manual_model.recommendation is None
    assert manual.selection.selected_entry_ids == [WORD]
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {WORD}


def test_manual_batch_refresh_does_not_silently_commit_a_different_set(course_path):
    _, paths, admission, learning = course_path
    session, _ = admission.open()
    assert admission.select_next(session, "2").plan.can_submit
    original = set(session.plan["entry_ids"])
    assert {WORD, GRAMMAR, BLOCKED} <= original
    paths.add_entries([WORD])
    result = admission.submit(session, expanded=())
    assert result.outcome == "rejected" and "重新确认" in result.message
    assert set(learning.queries.course_ids()) == {WORD}
    assert set(session.plan["entry_ids"]) == original - {WORD}
    assert "必要前置" not in result.model.plan.summary
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == original


def test_unpreviewed_prerequisite_cannot_slip_into_a_manual_save(course_path, monkeypatch):
    _, paths, admission, learning = course_path
    paths.add_entries([WORD])
    session, _ = admission.open()
    assert admission.select_entries(session, [BLOCKED]).plan.can_submit
    assert session.plan["entry_ids"] == [BLOCKED]
    original = paths.change_entries

    def concurrent_edit(*args, **kwargs):
        # After the service re-read, before the writer acquired its lock.
        paths.remove_entries([WORD])
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(paths, "change_entries", concurrent_edit)
        refused = admission.submit(session, expanded=(), prerequisites_open=True)
    assert refused.outcome == "rejected" and "重新确认" in refused.message
    assert not learning.queries.course_ids()
    assert session.plan["prerequisite_entry_ids"] == [WORD]
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {WORD, BLOCKED}


def test_recommendation_rechecks_readiness_and_optional_benefits_for_the_same_lesson(course_path, monkeypatch):
    from dataclasses import replace

    prefs, paths, admission, learning = course_path
    prefs.set_grammar_first(True)
    session, _ = admission.open(recommendation_id=GRAMMAR)
    original = session.recommendation
    updated = replace(original, ready_questions=original.ready_questions + 1, optional_words=())
    monkeypatch.setattr(paths, "recommend_new", lambda *args, **kwargs: updated)
    result = admission.submit(session, expanded=())
    assert result.outcome == "rejected" and result.model.recommendation == updated
    assert not learning.queries.course_ids()
    assert admission.submit(session, expanded=()).ok
    assert set(learning.queries.course_ids()) == {GRAMMAR}


def test_explicit_scope_and_pause_keep_their_precedence(course_path):
    prefs, paths, admission, _ = course_path
    prefs.set_grammar_first(True)
    session, _ = admission.open(recommendation_id=GRAMMAR)
    prefs.set_review_filter(ReviewFilterSetting(excluded_members=(GRAMMAR,)))
    assert paths.recommend_new(paths.overview(), kinds=lambda: KINDS).entry_id == SIBLING
    assert admission.submit(session, expanded=()).outcome == "rejected"
    prefs.set_focus(Focus(scope=FocusScope.node(CORE_ROUTE_ID, "section:word")))
    assert paths.recommend_new(paths.overview(), kinds=lambda: KINDS) is None


def test_route_end_suppresses_the_old_note_when_previewing_grammar(course_path, monkeypatch):
    prefs, paths, _, _ = course_path
    prefs.set_grammar_first(True)
    arrangement = SimpleNamespace(
        review_filter=SimpleNamespace(paused_members=lambda: ()),
        presenter=SimpleNamespace(end_note=lambda _: pytest.fail("kept the competing suggestion")),
    )
    monkeypatch.setattr(StudyPathRuntimeMixin, "study_arrangement", staticmethod(lambda _app: arrangement))
    app = SimpleNamespace(learning_preferences=lambda: {"enabled": KINDS})
    view = route_end_view(app, paths, paths.overview())
    assert view.note is None
    assert view.recommendation.entry_id == GRAMMAR


def test_pending_kana_and_next_stage_are_outside_the_recommendation_window(course_path):
    _, paths, _, _ = course_path
    overview = paths.overview()
    sections = overview["stages"][0]["units"][0]["sections"]
    overview["stages"].append({"units": [{"sections": [sections.pop(1)]}]})
    assert not list(near_frontier(overview))
    sections.append(overview["stages"].pop()["units"][0]["sections"][0])
    sections[0]["entries"].append({"kind": "kana", "id": "kana:pending", "state": "new"})
    assert not list(near_frontier(overview))
