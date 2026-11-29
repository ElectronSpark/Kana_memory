"""Application service for Settings -> 内容库 & precheck workflows (Design 13 S7.6b)."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .. import content_library_rules as rules
from ..app_clock import utc_now
from ..learning_content import get_learning_item


class ContentLibraryAppService:
    """Coordinates read/write calls against ContentLibraryService without UI/widget state."""

    def __init__(self, library_service: Any):
        self._library_service = library_service

    @property
    def library_service(self) -> Any:
        return self._library_service

    def installed_revisions(self, content_ids: Iterable[str]) -> dict[str, str]:
        """Revisions of installed core catalogue items (conflict rule c); read-only."""
        result: dict[str, str] = {}
        for content_id in content_ids:
            item = get_learning_item(content_id)
            if item is not None and item.get("revision") is not None:
                result[content_id] = str(item["revision"])
        return result

    def compute_differences(
        self,
        inspection: Any,
        *,
        installed_revisions_fn: Callable[[Iterable[str]], Mapping[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Phase 3/4 differences for the precheck page, from service reads only."""
        service = self._library_service
        manifest, check = inspection.manifest, inspection.precheck
        registry = service.registry()
        learned = service.learned_ids()
        existing = rules.registry_entry(registry, manifest["library_id"])
        upgrade = None
        if existing is not None:
            if existing["source"]["kind"] == "file":
                old = service.installed_manifest(existing)
                previous = {cid: "" for cid in (old["provides"]["items"] if old else ())}
                previous.update(old["fingerprints"] if old else {})
            else:
                previous = service.catalogue_fingerprints()
            upgrade = rules.upgrade_precheck(
                manifest,
                previous_fingerprints=previous,
                learned_ids=learned,
                previous_version=existing["library_version"],
            )
        conflicts = set(check.conflicting_ids)
        installed: dict[str, str] = {}
        for entry in rules.effective_entries(registry):
            if entry["library_id"] == manifest["library_id"] or entry["source"]["kind"] != "file":
                continue
            other = service.installed_manifest(entry)
            if other:
                for cid, revision in other.get("revisions", {}).items():
                    installed.setdefault(cid, revision)
        revisions_lookup = installed_revisions_fn or self.installed_revisions
        if manifest["profile"] != "core" and conflicts - set(installed):
            for cid, revision in revisions_lookup(sorted(conflicts - set(installed))).items():
                installed.setdefault(cid, revision)
        revision_errors = tuple(
            sorted(set(rules.revision_errors_of(manifest, installed, conflicts)) | set(check.revision_errors))
        )
        return {
            "upgrade": upgrade,
            "revision_errors": revision_errors,
            "stays_disabled": existing is not None and not existing["enabled"],
            "overrides": tuple(row["id"] for row in manifest["overrides"]),
            "signature": rules.pack_signature(inspection.report, registry),
            "checked_at": rules.now_utc_text(utc_now()),
        }

    def load_overview(self) -> dict[str, Any]:
        service = self._library_service
        return {
            "rows": service.libraries(),
            "pending": service.pending_restart(),
            "mismatch": service.root_mismatch(),
            "replaced": service.bundled_notice(),
        }

    def load_versions(self, library_id: str) -> dict[str, Any]:
        service = self._library_service
        return {
            "data": service.versions_of(library_id),
            "pending": service.pending_restart(),
        }

    def select_version(self, library_id: str, version_key: str) -> dict[str, Any]:
        return self._library_service.select_version(library_id, version_key)

    def select_bundled_core(self) -> dict[str, Any]:
        return self._library_service.select_bundled_core()

    def deletion_notice(self, library_id: str, version_keys: Iterable[str]) -> str:
        return self._library_service.deletion_notice(library_id, tuple(version_keys))

    def delete_versions(self, library_id: str, version_keys: Iterable[str]) -> dict[str, Any]:
        return self._library_service.delete_versions(library_id, tuple(version_keys))

    def trust_signing_key(self, inspection: Any, signature: Any, differences: Mapping[str, Any]) -> dict[str, Any]:
        service = self._library_service
        service.trust_signing_key(signature.public_key_id, signature.public_key)
        registry = service.registry()
        return {**differences, "signature": rules.pack_signature(inspection.report, registry)}
