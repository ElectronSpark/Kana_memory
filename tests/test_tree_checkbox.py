"""A programmatic tree repaint must not behave like a user selecting content."""
from types import SimpleNamespace
from unittest.mock import Mock
import sys

import pytest

from kanamemory.tree_checkbox import update_tree_checkbox


class EagerCheckbox:
    """Model native checked-change callbacks, including programmatic setters."""

    def __init__(self, handler):
        self.on_change = handler
        self._value = False
        self.enabled = True
        self._impl = SimpleNamespace(native=Mock())

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self._value = value
        if self.on_change:
            self.on_change(self)


def test_repainting_all_tree_states_does_not_toggle_selection_but_next_user_change_does():
    selections = []
    callback = lambda widget: selections.append(widget.value)
    checkbox = EagerCheckbox(callback)
    platform = SimpleNamespace(current_platform="android")
    # Includes the problematic all -> partial transition: native setChecked
    # changes true to false, but must not invoke a second parent-group toggle.
    for state, available, total in (("all", 2, 3), ("partial", 2, 3),
                                    ("none", 2, 3), ("none", 0, 3), ("none", 0, 0)):
        update_tree_checkbox(checkbox, platform, state,
                             {"new_count": available, "total_count": total, "added_count": total - available,
                              "selected_count": available if state == "all" else 1 if state == "partial" else 0}, "测试组")
        assert selections == []
        assert checkbox.on_change is callback
    checkbox.value = True
    assert selections == [True]


@pytest.mark.parametrize("total", [0, 3])
def test_android_parent_announces_when_optional_items_are_independent(total):
    checkbox = EagerCheckbox(lambda _: pytest.fail("Repaint triggered a selection"))
    update_tree_checkbox(checkbox, SimpleNamespace(current_platform="android"), "none",
                         dict(new_count=total, total_count=total, added_count=0, selected_count=0,
                              separate_count=2), "条件")
    assert checkbox.enabled is bool(total)
    label, status = checkbox._impl.native.setTreeAccessibility.call_args.args
    assert label == "选课，条件"
    assert "单独勾选" in status
    assert ("展开" in status) == (not total)


def test_windows_tree_names_distinguish_enrollment_from_review_and_follow_repaints(monkeypatch):
    from kanamemory.study_path_selection import NodeReviewStatus
    from kanamemory.tree_checkbox import update_review_checkbox

    states = SimpleNamespace(Indeterminate=2, Checked=1, Unchecked=0)
    forms = SimpleNamespace(CheckState=states)
    windows = SimpleNamespace(Forms=forms)
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Windows=windows))
    monkeypatch.setitem(sys.modules, "System.Windows", windows)
    monkeypatch.setitem(sys.modules, "System.Windows.Forms", forms)
    platform = SimpleNamespace(current_platform="windows")
    checkbox = EagerCheckbox(lambda _: pytest.fail("Repaint triggered a change"))
    native = checkbox._impl.native
    update_tree_checkbox(checkbox, platform, "none",
                         dict(total_count=2, new_count=1, added_count=1, selected_count=0), "条件")
    assert native.ThreeState and native.CheckState == states.Indeterminate
    assert (native.AccessibleName, native.AccessibleDescription) == ("选课，条件", "部分已加入")
    for count, state, text in ((2, 1, "参与复习"), (1, 2, "部分暂不复习"), (0, 0, "暂不复习")):
        update_review_checkbox(checkbox, platform, NodeReviewStatus(2, 2, count), "条件")
        assert native.CheckState == state
        assert (native.AccessibleName, native.AccessibleDescription) == ("复习，条件", text)


def test_native_refresh_failure_does_not_detach_the_users_change_handler():
    received = []

    def callback(widget):
        received.append(widget)

    checkbox = EagerCheckbox(callback)
    checkbox._impl.native.setMixed.side_effect = RuntimeError("view temporarily unavailable")
    with pytest.raises(RuntimeError, match="view temporarily unavailable"):
        update_tree_checkbox(checkbox, SimpleNamespace(current_platform="android"), "partial",
                             {"new_count": 2, "total_count": 3, "added_count": 1, "selected_count": 1}, "测试组")
    assert received == []
    assert checkbox.on_change is callback
    checkbox.value = True
    assert received == [checkbox]


def test_repeated_refresh_preserves_toga_raw_callback_and_its_single_widget_argument(capsys):
    from toga.handlers import wrapped_handler

    class TogaCheckbox(EagerCheckbox):
        @property
        def on_change(self):
            return self._on_change

        @on_change.setter
        def on_change(self, handler):
            self._on_change = wrapped_handler(self, handler)

        @EagerCheckbox.value.setter
        def value(self, value):
            self._value = value
            self.on_change()

    received = []

    def callback(widget):
        received.append(widget)

    checkbox = TogaCheckbox(callback)
    platform = SimpleNamespace(current_platform="android")
    for state in ("all", "partial", "none") * 10:
        update_tree_checkbox(checkbox, platform, state,
                             {"new_count": 2, "total_count": 3, "added_count": 1,
                              "selected_count": {"all": 2, "partial": 1, "none": 0}[state]}, "测试组")
        assert checkbox.on_change._raw is callback
        assert received == []
    checkbox.value = True
    assert received == [checkbox]
    assert not capsys.readouterr().err


@pytest.mark.parametrize("state,counts,visual,checked,enabled", [
    ("none", {"new_count": 2, "total_count": 3, "added_count": 1, "selected_count": 0}, "partial", False, True),
    ("all", {"new_count": 2, "total_count": 3, "added_count": 1, "selected_count": 2}, "all", True, True),
    ("none", {"new_count": 0, "total_count": 3, "added_count": 3, "selected_count": 0}, "added", True, True),
    ("none", {"new_count": 0, "total_count": 3, "added_count": 3, "selected_count": 0, "removed_count": 1}, "partial", False, True),
    ("none", {"new_count": 0, "total_count": 3, "added_count": 3, "selected_count": 0, "removed_count": 3}, "none", False, True),
    ("none", {"new_count": 0, "total_count": 0, "added_count": 0, "selected_count": 0}, "empty", False, False),
    ("partial", {"new_count": 3, "total_count": 3, "added_count": 0, "selected_count": 1}, "partial", False, True),
    ("none", {"new_count": 3, "total_count": 3, "added_count": 0, "selected_count": 0}, "none", False, True),
])
def test_parent_tree_indicator_includes_enrolled_children_without_selecting_them(state, counts, visual, checked, enabled):
    received = []
    checkbox = EagerCheckbox(lambda widget: received.append(widget.value))
    update_tree_checkbox(checkbox, SimpleNamespace(current_platform="android"), state, counts, "测试组")
    assert checkbox._study_selection_state == visual
    assert checkbox.value is checked and checkbox.enabled is enabled
    checkbox._impl.native.setMixed.assert_called_once_with(visual == "partial")
    assert not received


@pytest.mark.parametrize("reviewable,reviewed,visual,checked,enabled,desc", [
    (3, 3, "all", True, True, "参与复习"),
    (3, 1, "partial", False, True, "部分暂不复习"),
    (3, 0, "none", False, True, "暂不复习"),
    (0, 0, "empty", False, False, "无需复习"),
])
def test_review_tree_checkbox_states_do_not_trigger_callbacks(reviewable, reviewed, visual, checked, enabled, desc):
    from kanamemory.study_path_selection import NodeReviewStatus
    from kanamemory.tree_checkbox import update_review_checkbox

    received = []
    checkbox = EagerCheckbox(lambda widget: received.append(widget.value))
    status = NodeReviewStatus(total_count=max(reviewable, 1), reviewable_count=reviewable, reviewed_count=reviewed)
    update_review_checkbox(checkbox, SimpleNamespace(current_platform="android"), status, "测试组")
    assert checkbox._study_review_state == visual
    assert checkbox.value is checked and checkbox.enabled is enabled
    checkbox._impl.native.setMixed.assert_called_once_with(visual == "partial")
    checkbox._impl.native.setTreeAccessibility.assert_called_once_with("复习，测试组", desc)
    assert not received
