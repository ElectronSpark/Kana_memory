"""Rebuild only read-only teaching views after personal content changes."""
from .personal_content_versions import GENERATION


def generation(app):
    getter = getattr(getattr(app, 'store', None), 'get_setting', None)
    return getter(GENERATION, 0) if callable(getter) else 0


def refresh_return(app, previous):
    if generation(app) == previous.content_generation: return False
    name = previous.name; identity = previous.key[1] if len(previous.key) > 1 else None
    callback = None
    if name == 'example_detail':
        from . import example_runtime as _example_rt
        state = _example_rt.binding_state(previous.bindings, 'detail_state', '_example_detail_state', (identity, None))
        callback = lambda: app._render_example_detail(*state)
    elif name == 'lexical_example_detail' and identity:
        callback = lambda: app.show_lexical_example_detail(identity)
    elif name == 'word_detail' and identity:
        callback = lambda: app.show_word_detail(identity)
    elif name == 'learning_detail' and identity:
        from copy import deepcopy
        item = deepcopy(next((r for r in app.learning_items_available(views=True) if r['id'] == identity), None))
        if item: callback = lambda: app.show_learning_detail(item)
    elif name in {'item_examples', 'example_library', 'lexical_example_library'}:
        from . import example_runtime as _example_rt
        attr, legacy, method = {'item_examples': ('item_examples_state', '_item_examples_state', '_render_item_examples'),
            'example_library': ('library_state', '_example_library_state', '_render_example_library'),
            'lexical_example_library': ('lexical_library_state', '_lexical_example_library_state', '_render_lexical_example_library')}[name]
        state = _example_rt.binding_state(previous.bindings, attr, legacy)
        if state is not None: callback = lambda: getattr(app, method)(*state)
    if callback is None: return False
    from .page_restore import rebuild_return
    rebuild_return(app, previous, callback)
    return True
