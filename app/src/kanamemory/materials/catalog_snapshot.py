"""Freeze exact, effective teaching revisions for private material mappings."""
from .production import MAX_TARGETS, catalog_rows, text


def current_catalog(target_ids, *, lookup=None):
    if (not isinstance(target_ids, (list, tuple)) or not 1 <= len(target_ids) <= MAX_TARGETS
            or any(not isinstance(cid, str) for cid in target_ids)
            or len(set(target_ids)) != len(target_ids)):
        raise ValueError("每批请选择 1—48 个不同的现有学习项。")
    if lookup is None:
        from ..learning_content import learning_item_view
        lookup = learning_item_view
    from ..material_review import presentation_fingerprint
    rows = []
    for cid in target_ids:
        text(cid, 256)
        item = lookup(cid)
        if not item or item.get("id") != cid:
            raise ValueError("私用包关联的学习项已缺失或发生重定向，请重新核对。")
        rows.append({"id": cid, "title": item.get("title"), "meaning": item.get("meaning"),
                     "target_sha256": presentation_fingerprint(item)})
    return catalog_rows(rows)
