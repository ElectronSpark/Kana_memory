"""Headless ownership of the exact study-store pair captured by a private host.

The view may inspect current ownership, but cannot read or update learner data
through this object. No page, widget, registry, or database setup lives here.
"""
from __future__ import annotations


class PrivateHostScope:
    def __init__(self, app):
        self._app = app
        self._study_store = app.store
        self._learning_store = app.learning_store
        if self._learning_store.store is not self._study_store:
            raise ValueError("材料页面与当前档案不一致。")

    def captured_stores(self):
        """Original pair, retained only for the existing host's ownership handles."""
        return self._study_store, self._learning_store

    def is_current(self):
        """Keep the original exact-object checks, not a path/name equivalence."""
        return (self._app.store is self._study_store
                and self._app.learning_store is self._learning_store)
