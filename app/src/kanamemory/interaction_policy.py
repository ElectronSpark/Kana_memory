"""Route and answer layout rules shared by retained and native views."""

ROOT_TABS = (('home', '今日', 'show_home'), ('practice_hub', '练习', 'show_practice_hub'),
             ('learning_library', '学习库', 'show_learning_library'), ('settings_hub', '设置', 'show_settings_hub'))


PRACTICE_PAGES = {"question", "word_question", "ink_question", "feedback", "session_done", "session_wait", "dependency_wait"}
DETAIL_PAGES = {"kana_detail", "kana_readings", "word_detail", "word_references",
                "character_catalog", "character_readings", "source", "notices", "progress", "cards", "card_detail",
                "learning_detail", "learning_feedback_detail", "learning_sources", "learning_dependencies", "learning_settings", "study_orientation", "learning_data", "learning_records", "record_manager", "prompt_settings",
                "item_examples", "example_detail", "example_sources", "example_picker", "example_editor", "example_library", "example_exchange",
                "lexical_example_detail", "lexical_example_sources", "lexical_example_library",
                "study_path", "study_stage", "study_unit", "study_section", "study_path_notes",
                "question_bank_lessons", "question_bank_item", "question_bank_detail",
                "question_changes", "question_editor",
                "records_browse", "records_browse_item_detail", "records_browse_kana_detail",
                "ai_center", "ai_form", "ai_target_picker", "ai_inbox", "ai_proposal", "ai_question_preview", "ai_candidate", "ai_service", "material_tasks", "material_task", "material_verification", "material_study", "material_enrollment", "material_selection", "material_reader", "material_local", "material_share_inbox"}
REPORT_PAGES = {"report_editor", "report_list", "report_detail", "feedback_analysis", "feedback_batch"}
QUESTION_PAGES = {"question", "word_question", "ink_question"}
VERB_PAGES = {"verb_question", "verb_result", "verb_done", "verb_setup", "verb_options",
              "verb_track", "verb_chapter", "verb_read"}
DETAIL_PAGES = DETAIL_PAGES | VERB_PAGES

RESULT_ROUTE = {
    "learning_question": "learning_feedback", "question": "feedback", "word_question": "feedback",
    "ink_question": "feedback", "retention_question": "retention_feedback",
    "diagnostic_question": "diagnostic_feedback", "tutor_question": "tutor_feedback",
    "ai_question": "ai_feedback", "verb_question": "verb_result",
    "learning_batch_quiz": "learning_batch_quiz", "learning_guide": "learning_guide",
    "practice_deck": "practice_deck",
}
QUESTIONS = frozenset(RESULT_ROUTE)
RESULTS = frozenset(RESULT_ROUTE.values()) - QUESTIONS
SUPPORT = frozenset({
    "verb_setup", "verb_options", "verb_done", "verb_track", "verb_chapter", "verb_read",
    "learning_intro", "learning_card", "learning_prerequisite", "learning_dependencies", "learning_wait",
    "learning_done", "kana_queue_assembly", "free_ink", "learning_familiarity", "study_reference", "tutor_wait",
    "kana_detail", "kana_readings", "learning_sources",
    "learning_feedback_detail", "course_recovery_reference", "kana_introduction", "kana_intro_wait",
    "session_wait", "dependency_wait", "session_done", "extra_intro", "retention_wait", "retention_done",
    "diagnostic_wait", "diagnostic_done", "ai_question_preview", "ai_practice_done",
})


ANSWER_PAGES = frozenset({"feedback", "learning_feedback", "learning_guide", "ai_feedback", "retention_feedback",
                          "diagnostic_feedback", "practice_deck", "verb_result"})
# Question pages whose prompt can be a sound (the page decides when it is).
PROMPT_PAGES = frozenset({"word_question", "ink_question", "learning_question", "tutor_question",
                          "diagnostic_question", "practice_deck", "verb_question"})

ROOT_ROUTES = frozenset(key for key, _, _ in ROOT_TABS)
_SETTINGS = {
    "learning_settings", "prompt_settings", "settings", "ai_service", "learning_data", "notices",
    "record_manager", "learning_records", "progress", "material_budget_settings", "content_libraries",
}
_PRACTICE = PRACTICE_PAGES | VERB_PAGES | {
    "practice_setup", "word_drill_setup", "extra_intro", "free_ink", "kana_introduction",
    "kana_intro_wait", "practice_deck", "romaji_tool",
}


def root_tab(route):
    if route in ROOT_ROUTES:
        return route
    if route in REPORT_PAGES | _SETTINGS or route.startswith(("records_browse", "content_library_")):
        return "settings_hub"
    if route in _PRACTICE or route.startswith(("diagnostic_", "retention_", "tutor_", "ai_")):
        return "practice_hub"
    if route.startswith(("study_", "learning_", "course_")) and route not in {
        "learning_detail", "learning_sources", "learning_dependencies",
    }:
        return "home"
    return "learning_library"


def hide_tabs(route, *, focused, practice_context):
    return (focused or practice_context or route in QUESTIONS | RESULTS | VERB_PAGES
            or route in REPORT_PAGES - {"report_list"})


def choice_layout(group, dual):
    """Only an explicit opt-in changes the four-choice layout. Never infer it from width."""
    options = group["children"]
    group.update(choiceBank=True, immediate=any(b.get("enabled") for b in options), columns=2 if dual and len(options) == 4 else 1)
    for button in options:
        size = 22 if button.get("study") and len(button["text"]) <= 8 else 17
        button.update(choice=True, height=max(56, button.get("height", 0)), size=max(size, button.get("size", 0)))
