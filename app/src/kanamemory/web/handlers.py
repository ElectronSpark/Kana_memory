"""Central registration of all domain Web handlers onto WebShellController."""
from __future__ import annotations

from .handlers_ai import register_ai_handlers
from .handlers_browse import register_browse_handlers
from .handlers_course import register_course_handlers
from .handlers_examples import register_examples_handlers
from .handlers_home import register_home_handlers
from .handlers_kana import register_kana_handlers
from .handlers_path import register_path_handlers
from .handlers_retention import register_retention_handlers
from .handlers_settings import register_settings_handlers
from .handlers_system import register_system_handlers
from .shell import WebShellController


def register_all_handlers(shell: WebShellController) -> None:
    """Attach all domain handler modules to ``shell`` and refresh the initial home screen."""
    register_home_handlers(shell)
    register_path_handlers(shell)
    register_course_handlers(shell)
    register_kana_handlers(shell)
    register_browse_handlers(shell)
    register_settings_handlers(shell)
    register_retention_handlers(shell)
    register_examples_handlers(shell)
    register_ai_handlers(shell)
    register_system_handlers(shell)
    shell.actor.call(lambda rt: shell._open_initial_home(rt, replace=True))
