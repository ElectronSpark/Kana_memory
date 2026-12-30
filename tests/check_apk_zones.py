"""Offline host check of packaged TZif files with KanaMemory's actual clock.

Run as a dedicated CLI process with -I -B. Only the optional --study-day
integration check needs the app's installed dependencies. No APK code runs.
"""
import argparse
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import zoneinfo


# All data files in the 2026.5 wheel, excluding package code and metadata.
DATA_SHA = "49b00633806f7432a562ecb4004fab6ccc900b64e25533c37882608ecde25b90"
NOTICES = {
    "LICENSE": "df58f69ea88683035d720b5375bcef0cf5aeaa98a1d098d572e0992c378deb46",
    "LICENSE_APACHE": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
}
ZONES = ("Asia/Tokyo", "America/New_York", "Europe/London")


def require(test, message):
    if not test:
        raise ValueError(message)


def packaged(apk):
    entries, notices = {}, {}
    with ZipFile(apk) as outer:
        for item in outer.infolist():
            if item.filename not in ("assets/chaquopy/app.imy", "assets/chaquopy/requirements-common.imy"):
                continue
            with ZipFile(BytesIO(outer.read(item))) as inner:
                for info in inner.infolist():
                    name = info.filename
                    if not name.startswith(("tzdata/", "tzdata-", "kanamemory/licenses/tzdata/")) or info.is_dir():
                        continue
                    if info.file_size > 2_000_000:
                        raise ValueError("Oversized tzdata entry")
                    leaf = name.rsplit("/", 1)[-1]
                    if leaf in NOTICES and sha256(inner.read(info)).hexdigest() == NOTICES[leaf]:
                        notices[leaf] = name
                    elif name.startswith(("tzdata/zoneinfo/", "tzdata/zones")) and not name.endswith((".py", ".pyc")):
                        require(name not in entries, "Duplicate zone data: " + name)
                        entries[name] = inner.read(info)
    count = sum(data.startswith(b"TZif") for data in entries.values())
    require(count == 598, f"Expected 598 packaged TZif entries, got {count}")
    digest = sha256(b"".join(name.encode() + b"\0" + sha256(data).digest()
                             for name, data in sorted(entries.items()))).hexdigest()
    require(digest == DATA_SHA, "Zone data differs from tzdata 2026.5")
    require(notices.keys() == NOTICES.keys(), f"Missing or mismatched license: {NOTICES.keys()-notices.keys()}")
    return entries, {"data_sha256": digest, "data_files": len(entries), "tzif": count, "notices": notices}


def run(apk, src, study_day):
    entries, report = packaged(apk)
    require((src / "kanamemory/app_clock.py").is_file(), "Expected the application source tree")
    sys.path.insert(0, str(src.resolve()))
    with TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        for zone in ZONES:
            target = base / "tz" / zone
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(entries["tzdata/zoneinfo/" + zone])
        # Disable both system paths and the alternate PyPI resource provider.
        zoneinfo.reset_tzpath([str(base / "tz")])
        zoneinfo.ZoneInfo.clear_cache()
        sys.modules["tzdata"] = None
        try:
            zoneinfo.ZoneInfo("Asia/Seoul")
        except zoneinfo.ZoneInfoNotFoundError:
            pass
        else:
            raise ValueError("Unexpected host timezone fallback")
        from kanamemory import app_clock as clock

        cases = {}
        for zone, winter, summer in zip(ZONES, (9, -5, 0), (9, -4, 1)):
            for month, offset in (("01", winter), ("07", summer)):
                actual = clock.localize(f"2026-{month}-15T12:00:00Z", zone)
                require(actual.utcoffset() == timedelta(hours=offset), zone + " offset")
                cases[zone + "/" + month] = actual.isoformat()

        for zone, before, first, second in (
            ("Asia/Tokyo", "2026-01-31T14:59:59Z", "2026-01-31T23:59:59+09:00", "2026-02-01T00:00:00+09:00"),
            ("America/New_York", "2026-03-08T06:59:59Z", "2026-03-08T01:59:59-05:00", "2026-03-08T03:00:00-04:00"),
            ("America/New_York", "2026-11-01T05:59:59Z", "2026-11-01T01:59:59-04:00", "2026-11-01T01:00:00-05:00"),
        ):
            timer = clock.FrozenClock(before, zone)
            with clock.using_clock(timer):
                require(clock.local_now().isoformat() == first, zone + " pre-transition")
                timer.advance(1)
                require(clock.local_now().isoformat() == second, zone + " post-transition")
                cases[zone + "/" + before] = [first, second]
        report["clock"] = cases
        if study_day:
            from kanamemory.domain import StudyStore
            days = {}
            for zone, start, hours in (
                ("Asia/Tokyo", "2026-01-31T15:00:00Z", 24),
                ("America/New_York", "2026-03-08T05:00:00Z", 23),
                ("America/New_York", "2026-11-01T04:00:00Z", 25),
            ):
                instant = datetime.fromisoformat(start)
                end = instant + timedelta(hours=hours)
                with StudyStore(base / str(hours), time_zone=zone) as store:
                    require(store.time_zone == zone, "Store fell back to host")
                    require(store.study_day_end(instant) == end, "Wrong day boundary")
                    day = store.study_day(instant)
                    require(store.study_day(end - timedelta(seconds=1)) == day, "Early rollover")
                    require(store.study_day(end) == day + timedelta(days=1), "Missing rollover")
                    days[start] = hours
            report["study_day_hours"] = days
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--src", type=Path, default=Path(__file__).resolve().parents[1] / "app/src")
    parser.add_argument("--study-day", action="store_true", help="Also use real StudyStore with fresh synthetic data")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.apk, args.src, args.study_day), indent=2))
    except ValueError as exc:
        parser.error(str(exc))
