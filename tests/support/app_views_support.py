"""Unified test accessors for browse, cards, settings & model/reset state (Design 13 S7.8b)."""
from __future__ import annotations

from typing import Any

from kanamemory import app_views_runtime as _rt


def kana_page(app: Any) -> Any:
    return _rt.peek_kana_page(app)


def words_page(app: Any) -> Any:
    return _rt.peek_words_page(app)


def cards_page(app: Any) -> Any:
    return _rt.peek_cards_page(app)


def settings_page(app: Any) -> Any:
    return _rt.peek_settings_page(app)


def kana_filter(app: Any) -> Any:
    page = kana_page(app)
    return page.kana_filter if page is not None else app.kana_filter


def kana_grid(app: Any) -> Any:
    page = kana_page(app)
    return page.kana_grid if page is not None else app.kana_grid


def set_kana_page(app: Any, *, kana_filter_ctrl: Any, kana_grid_ctrl: Any) -> None:
    from kanamemory.app_views.model import KanaPageBinding

    _rt.bind_kana_page(app, KanaPageBinding(kana_filter=kana_filter_ctrl, kana_grid=kana_grid_ctrl))


def card_query(app: Any) -> Any:
    page = cards_page(app)
    return page.card_query if page is not None else app.card_query


def card_state_picker(app: Any) -> Any:
    page = cards_page(app)
    return page.card_state_picker if page is not None else app.card_state_picker


def card_results(app: Any) -> Any:
    page = cards_page(app)
    return page.card_results if page is not None else app.card_results


def card_page_label(app: Any) -> Any:
    page = cards_page(app)
    return page.card_page_label if page is not None else app.card_page_label


def card_offset(app: Any) -> int:
    page = cards_page(app)
    return page.card_offset if page is not None else app.card_offset


def card_previous_button(app: Any) -> Any:
    page = cards_page(app)
    return page.card_previous_button if page is not None else app.card_previous_button


def card_next_button(app: Any) -> Any:
    page = cards_page(app)
    return page.card_next_button if page is not None else app.card_next_button


def model_panel(app: Any) -> Any:
    page = settings_page(app)
    return page.model_panel if page is not None else app.model_panel


def settings_message(app: Any) -> Any:
    page = settings_page(app)
    return page.settings_message if page is not None else app.settings_message


def pitch_contour_switch(app: Any) -> Any:
    page = settings_page(app)
    return page.pitch_contour_switch if page is not None else app.pitch_contour_switch


def pitch_number_switch(app: Any) -> Any:
    page = settings_page(app)
    return page.pitch_number_switch if page is not None else app.pitch_number_switch


def set_settings_page(
    app: Any,
    *,
    model_panel_ctrl: Any,
    settings_message_ctrl: Any,
    pitch_contour_ctrl: Any,
    pitch_number_ctrl: Any,
) -> None:
    from kanamemory.app_views.model import SettingsPageBinding

    _rt.bind_settings_page(
        app,
        SettingsPageBinding(
            model_panel=model_panel_ctrl,
            settings_message=settings_message_ctrl,
            pitch_contour_switch=pitch_contour_ctrl,
            pitch_number_switch=pitch_number_ctrl,
        ),
    )


def model_message(app: Any) -> str:
    return _rt.model_message(app)


def set_model_message(app: Any, value: str) -> None:
    _rt.set_model_message(app, value)


def model_checking(app: Any) -> bool:
    return _rt.model_checking(app)


def set_model_checking(app: Any, value: bool) -> None:
    _rt.state(app).model_checking = bool(value)


def model_downloading(app: Any) -> bool:
    return _rt.model_downloading(app)


def set_model_downloading(app: Any, value: bool) -> None:
    _rt.state(app).model_downloading = bool(value)


def service_message(app: Any) -> str:
    return _rt.service_message(app)


def set_service_message(app: Any, value: str) -> None:
    _rt.set_service_message(app, value)


def is_deleting_learning_data(app: Any) -> bool:
    return _rt.is_deleting_learning_data(app)


def set_deleting_learning_data(app: Any, value: bool) -> None:
    _rt.set_deleting_learning_data(app, value)
