from datetime import datetime, timezone
from types import SimpleNamespace

from kanamemory.bridge_dispatch import Direction, _choose, mode

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_replay_only_and_waits_stay_with_direction():
    assert mode(SimpleNamespace(get_setting=lambda *_: "spread")) == "off"
    read = Direction(("one", "reading"), NOW)
    listen = Direction(("one", "listening"), NOW)
    weak = Direction(("two", "reading"), NOW, weak=True)
    assert _choose([read, listen], [], {listen.key: 2}, NOW, spread=True)[0] == 1
    assert _choose([read, listen, weak], [], {listen.key: 2}, NOW, spread=True)[0] == 2
    assert _choose([read, listen, weak], [], {listen.key: 3}, NOW, spread=True)[0] == 1
    assert _choose([read, listen], [], {listen.key: 2}, NOW)[0] == 0


def test_replay_breaks_equal_wait_by_recency_but_never_skips_longest():
    a = Direction(("a", "reading"), NOW)
    b = Direction(("b", "reading"), NOW)
    assert _choose([a, b], ["a"], {a.key: 3, b.key: 3}, NOW, spread=True)[0] == 1
    assert _choose([a, b], ["a"], {a.key: 4, b.key: 3}, NOW, spread=True)[0] == 0
    assert _choose([a, b], ["b", "a", "c"], {}, NOW, spread=True)[0] == 1
