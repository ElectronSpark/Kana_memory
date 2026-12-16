"""AI service form with write-only native credential and endpoint controls."""

from .native_study_pages import StudyPage, form
from .native_widget_controls import UnsupportedWidget, set_value, widget_parts


class ServiceSettingsPage:
    def __init__(self, built):
        self.built = built
        self.address = str(built.url_input.value or "")
        self.reply_address = self.address
        self.address_revision = 0
        self.key_revision = 0
        self.key_pending = False

    def edit_address(self, value):
        self.reply_address = value or self.address
        set_value(self.built.url_input, self.reply_address)

    def edit_key(self, value):
        self.key_pending = bool(value)
        set_value(self.built.key_input, value)

    def page(self):
        built = self.built
        current = str(built.url_input.value or "")
        if current != self.reply_address:
            self.address = self.reply_address = current
            self.address_revision += 1
        if self.key_pending and not built.key_input.value:
            self.key_pending = False
            self.key_revision += 1
        p = StudyPage()
        p.private_fields = {
            f"ai.connection.{built.url_input.id}": (
                self.edit_address,
                "输入新地址，留空保留已配置地址" if self.address else "API 基础地址",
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
        secrets = [value for value in (current, str(built.key_input.value or "")) if value]

        def redact(parts):
            for part in parts:
                label = part.get("text", "")
                for secret in secrets:
                    label = label.replace(secret, "••••")
                if label != part.get("text", ""):
                    part["text"] = label
                redact(part.get("children", ()))

        redact(parts)
        return p.page([form("服务连接", *parts)], layout="secure")
