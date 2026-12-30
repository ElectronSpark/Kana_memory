"""AI service form with write-only native credential and endpoint controls."""

from .native_study_pages import StudyPage, form
from .native_widget_controls import UnsupportedWidget, set_value, widget_parts


class ServiceSettingsPage:
    def __init__(self, built, *, address_dependents=()):
        self.built = built
        self.address = str(built.url_input.value or "")
        self.address_dependents = address_dependents
        self.dependent_defaults = tuple(control.value for control in address_dependents)
        self.address_revision = 0
        self.key_revision = 0
        self.key_pending = False

    def edit_address(self, value):
        set_value(self.built.url_input, value or self.address)

    def set_default_address(self, address):
        self.address = address
        self.dependent_defaults = tuple(control.value for control in self.address_dependents)
        self.address_revision += 1
        set_value(self.built.url_input, address)

    def discard_address_draft(self):
        if self.built.url_input.value == self.address:
            return False
        for control, value in zip(self.address_dependents, self.dependent_defaults, strict=True):
            set_value(control, value)
        set_value(self.built.url_input, self.address)
        self.address_revision += 1
        return True

    def edit_key(self, value):
        self.key_pending = bool(value)
        set_value(self.built.key_input, value)

    def page(self):
        built = self.built
        current = str(built.url_input.value or "")
        if self.key_pending and not built.key_input.value:
            self.key_pending = False
            self.key_revision += 1
        p = StudyPage()
        p.private_fields = {
            f"ai.connection.{built.url_input.id}": (
                self.edit_address,
                "输入新地址，留空使用当前服务地址" if self.address else "API 基础地址",
                self.address_revision,
            ),
            f"ai.connection.{built.key_input.id}": (
                self.edit_key, "留空继续使用该地址的密钥", self.key_revision,
            ),
        }
        try:
            parts = widget_parts(p, built.children, "ai.connection")
        except UnsupportedWidget:
            return None
        secrets = sorted({value for value in (self.address, current, str(built.key_input.value or "")) if value},
                         key=len, reverse=True)

        def redact(parts):
            for part in parts:
                for field in ("text", "title", "subtitle", "description", "hint"):
                    if isinstance(label := part.get(field), str):
                        for secret in secrets:
                            label = label.replace(secret, "••••")
                        part[field] = label
                redact(part.get("children", ()))

        redact(parts)
        return p.page([form("服务连接", *parts)], layout="secure")
