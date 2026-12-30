"""Publish a private preview visit only after its source and draft are ready.

All effects before publication are local/read-only. Never restore an old offer:
a synchronous host callback may have successfully opened another visit.
"""
from copy import deepcopy

from .private_session import PrivateMaterialSession, make_offer
from .selection_state import selection_snapshot


def start_preview(service, prepare, read_bytes, selected_ids, *, load_checkpoint, active):
    if (not isinstance(selected_ids, (list, tuple)) or not 1 <= len(selected_ids) <= 8
            or any(not isinstance(cid, str) for cid in selected_ids) or len(set(selected_ids)) != len(selected_ids)
            or not all(callable(fn) for fn in (prepare, read_bytes, load_checkpoint, active))):
        raise ValueError("请重新确认当前材料选择。")
    selected = tuple(selected_ids)
    store, learning = service.store, service.learning_store
    original = getattr(service, "_private_material_offer", None)
    ownership = [original]

    def live():
        return (active() is True and service.store is store and service.learning_store is learning
                and learning is not None and learning.store is store
                and getattr(service, "_private_material_offer", None) is ownership[0])

    def require_live():
        if not live():
            raise ValueError("材料页面或当前会话已变化，原会话未被覆盖。")

    require_live()
    job, data = prepare()  # Refresh binding without publishing an offer.
    require_live()
    recommendation = service.recommend_private_material(job, limit=8, max_new_targets=2)
    require_live()  # In particular, do not read a draft after a callback leaves.
    offer = make_offer(job, data, recommendation)
    if not set(selected).issubset({row["entry_id"] for row in offer["choices"]}):
        raise ValueError("所选片段尚不符合当前先修要求。")
    require_live()
    saved = deepcopy(load_checkpoint(offer["pack_sha256"], tuple(sorted(selected))))
    require_live()

    def eligible(ids):
        if not live():
            return False
        snapshot = selection_snapshot(ids, learning)
        return live() and all(snapshot["checks"][cid]["ready"] for cid in ids)

    session = None
    try:
        session = PrivateMaterialSession(read_bytes, offer, selected, active=live, eligibility=eligible, checkpoint=saved)
        view = session.view()
        published = deepcopy(offer)
        require_live()
        # No host callback between this comparison and publication. Ownership
        # follows the exact new object, not value equality with a later offer.
        service._private_material_offer = published
        ownership[0] = published
        return session, view, offer, saved
    except Exception:
        if session is not None:
            session.close()
        raise
