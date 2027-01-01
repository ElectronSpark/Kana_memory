"""Current learner records: one bounded transport and one current schema.

No SQL/schema from an input is executed. Raw JSON strings remain byte-for-byte
unchanged in this transport; existing semantic validators run before restore.
"""
from __future__ import annotations

import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import zipfile
import zlib
import weakref
from collections.abc import Mapping

FORMAT = 'kanamemory-learning-records'
SCOPED_EXPORT_FORMAT = 'kanamemory-learning-records-export'
VERSION = 1
# Old ZIP readers deliberately reject unknown manifest fields. No data is stripped
# to make a backup containing a newer question type look like an old one.
SENTENCE_BACKUP_KIND = 'vocab_sentence_reading_choice'
ZIP_CONTAINER = 'zip-json-v1'
ZIP_MAGIC = (b'PK\x03\x04', b'PK\x05\x06')
BLOCK = 64 * 1024
EXPANDED_LIMIT = 1024 * 1024 * 1024  # disk budget; never one expanded allocation
ROW_LIMIT = 129 * 1024 * 1024
TABLE_ROW_LIMIT = 1000000
PREFIX = ('{"format":"' + FORMAT + '"').encode()
_ZIP_DATE = (2026, 1, 1, 0, 0, 0)
_HEX64 = frozenset('0123456789abcdef')


def is_zip_archive(data) -> bool:
    return isinstance(data, (bytes, bytearray)) and len(data) >= 4 and bytes(data[:4]) in ZIP_MAGIC


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('备份分块含重复字段。')
        value[key] = item
    return value


def _load(data):
    return json.loads(data, object_pairs_hook=_unique,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def _guide_needs_sentence(checkpoint):
    if not isinstance(checkpoint, dict):
        return False
    active = checkpoint.get('guide_question')
    sequence = checkpoint.get('guide_sequence')
    return (isinstance(active, dict) and active.get('kind') == SENTENCE_BACKUP_KIND
            or isinstance(sequence, list) and any(
                isinstance(q, dict) and q.get('kind') == SENTENCE_BACKUP_KIND for q in sequence))


def needs_sentence_reader(name, row):
    """Inspect typed records, never infer a requirement from a lesson or a setting switch."""
    if name == 'learning_question':
        return row.get('kind') == SENTENCE_BACKUP_KIND
    if name == 'learning_content':
        return _guide_needs_sentence(_load(row.get('checkpoint_json') or '{}'))
    if name != 'app_setting':
        return False
    key = row.get('key')
    if not isinstance(key, str) or not key.startswith(('ability_teaching_v1:', 'learning_replacement_v1:guide:')):
        return False
    value = _load(row.get('value_json') or '{}')
    if not isinstance(value, dict):
        return False  # The owning validator checks the schema.
    if key.startswith('learning_replacement_v1:guide:'):
        return any(_guide_needs_sentence(value.get(k)) for k in ('before', 'after'))
    additions = value.get('additions')
    return isinstance(additions, dict) and any(
        isinstance(v, dict) and _guide_needs_sentence(_load(v.get('checkpoint_json') or '{}'))
        for v in additions.values())


def names():
    from .progress_backup import TABLES, _teaching_tables
    from .learning_store import TABLES as LEARNING_TABLES
    return (*TABLES, *LEARNING_TABLES, *_teaching_tables())


class _ArchiveTooLarge(ValueError):
    """Only the compressed outer limit can benefit from stronger compression."""


def _zip_info(filename, level=6):
    info = zipfile.ZipInfo(filename, date_time=_ZIP_DATE)
    info.compress_type = zipfile.ZIP_DEFLATED
    if hasattr(info, 'compress_level'):
        info.compress_level = level
    return info


def _small_flat_row(row):
    """Limit the one-shot encoder to flat rows of bounded input size."""
    if type(row) is not dict:
        return False
    budget = BLOCK // 6 - 24 * len(row)
    for key, value in row.items():
        if type(key) is not str:
            return False
        budget -= len(key)
        if type(value) is str:
            budget -= len(value)
        elif type(value) is int:
            budget -= value.bit_length()
        elif type(value) not in (float, bool, type(None)):
            return False
        if budget < 0:
            return False
    return True


def encode_zip_tables(
    table_specs,
    *,
    format_name=FORMAT,
    version=VERSION,
    algorithm_version,
    created_at_utc,
    outer_limit,
    extra_files=None,
    manifest_extra=None,
    cancel_check=None,
    table_level=6,
):
    """Stream table iterables into a bounded multi-JSON ZIP archive.

    Each table becomes ``tables/<name>.json`` containing a JSON array of row
    objects (one compact object per line for streaming decode and direct human
    inspection), alongside a root ``manifest.json`` with per-file SHA-256 and
    row counts.
    """
    check = cancel_check or (lambda: None)
    check()
    output = BytesIO()
    expanded = 0
    manifests = []
    has_sentence = False
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(',', ':'))

    def account(size):
        nonlocal expanded
        expanded += size
        if expanded > EXPANDED_LIMIT:
            raise ValueError('备份超过分阶段恢复的磁盘数据上限（1 GiB）。')

    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, columns, row_iter in table_specs:
            check()
            cols = list(columns)
            if not cols or len(set(cols)) != len(cols):
                raise ValueError('备份表大小或结构超出限制。')
            member_name = 'tables/' + name + '.json'
            digest = hashlib.sha256()
            file_bytes = 0
            row_count = 0
            with archive.open(_zip_info(member_name, table_level), 'w') as stream:
                buffered = bytearray()

                def flush():
                    if not buffered:
                        return
                    check()
                    digest.update(buffered)
                    stream.write(buffered)
                    buffered.clear()

                def write_chunk(raw):
                    nonlocal file_bytes
                    account(len(raw))
                    file_bytes += len(raw)
                    if len(buffered) + len(raw) > BLOCK:
                        flush()
                    if len(raw) >= BLOCK:
                        check()
                        digest.update(raw)
                        stream.write(raw)
                    else:
                        buffered.extend(raw)

                for index, values in enumerate(row_iter):
                    if index % 256 == 0:
                        check()
                        if output.tell() > outer_limit:
                            raise _ArchiveTooLarge('压缩学习备份超过文件大小限制（64 MiB）。')
                    if row_count >= TABLE_ROW_LIMIT:
                        raise ValueError('备份表大小或结构超出限制。')
                    write_chunk(b'[\n' if row_count == 0 else b',\n')
                    row_obj = values if isinstance(values, Mapping) else dict(zip(cols, values))
                    if format_name == FORMAT and not has_sentence and needs_sentence_reader(name, row_obj):
                        has_sentence = True
                    if _small_flat_row(row_obj):
                        raw = encoder.encode(row_obj).encode('utf-8')
                        if len(raw) > ROW_LIMIT:
                            raise ValueError('备份单行超过安全解码上限。')
                        write_chunk(raw)
                    else:
                        row_bytes = 0
                        for part in encoder.iterencode(row_obj):
                            for start in range(0, len(part), BLOCK // 4):
                                chunk = part[start:start + BLOCK // 4].encode('utf-8')
                                row_bytes += len(chunk)
                                if row_bytes > ROW_LIMIT:
                                    raise ValueError('备份单行超过安全解码上限。')
                                write_chunk(chunk)
                    row_count += 1
                write_chunk(b'[]\n' if row_count == 0 else b'\n]\n')
                flush()
            if output.tell() > outer_limit:
                raise _ArchiveTooLarge('压缩学习备份超过文件大小限制（64 MiB）。')
            manifests.append({
                'name': name,
                'file': member_name,
                'columns': cols,
                'rows': row_count,
                'bytes': file_bytes,
                'sha256': digest.hexdigest(),
            })
        if extra_files:
            for member_name, payload in extra_files.items():
                check()
                raw = payload if isinstance(payload, bytes) else _json(payload).encode('utf-8')
                account(len(raw))
                archive.writestr(_zip_info(member_name), raw)
        manifest = {
            'format': format_name,
            'version': version,
            'container': ZIP_CONTAINER,
            'algorithm_version': algorithm_version,
            'created_at_utc': created_at_utc,
            'tables': manifests,
        }
        if format_name == FORMAT and has_sentence:
            manifest['requires_question_kind'] = SENTENCE_BACKUP_KIND
        if manifest_extra:
            manifest.update(manifest_extra)
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')
        account(len(manifest_bytes))
        archive.writestr(_zip_info('manifest.json'), manifest_bytes)
    result = output.getvalue()
    if len(result) > outer_limit:
        raise _ArchiveTooLarge('压缩学习备份超过文件大小限制（64 MiB）。')
    return result


def encode(store, *, outer_limit, cancel_check=None, legacy_stream=False):
    """Stream one snapshot, retrying at the original level only near the ZIP limit."""
    from .domain import ALGORITHM_VERSION, utc_now
    from .progress_backup import _empty_teaching_tables
    check = cancel_check or (lambda: None)
    check()
    defaults = _empty_teaching_tables()
    defaults['learning_meta'] = [{'key': 'schema_version', 'value': '1'}]
    manifests, readers = [], []
    for name in names():
        present = store._db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        if present:
            columns = [row[1] for row in store._db.execute('PRAGMA table_info(' + name + ')')]
            count = store._db.execute('SELECT count(*) FROM ' + name).fetchone()[0]
            readers.append((name, columns, None))
        else:
            # Schema is still app-owned. A never-opened course/AI area exports
            # the same default empty metadata as the legacy exporter.
            from .learning_store import ensure_schema
            from . import learning_evidence, tutor_memory
            schema = sqlite3.connect(':memory:')
            try:
                ensure_schema(schema)
                learning_evidence.ensure_schema(schema)
                tutor_memory.ensure_schema(schema)
                columns = [row[1] for row in schema.execute('PRAGMA table_info(' + name + ')')]
            finally:
                schema.close()
            rows = defaults.get(name, [])
            count = len(rows)
            readers.append((name, columns, rows))
        if count > TABLE_ROW_LIMIT or not columns:
            raise ValueError('备份表大小或结构超出限制。')
        manifests.append({'name': name, 'columns': columns, 'rows': count})

    created_at = utc_now().isoformat()
    levels = (3, 6) if not legacy_stream and hasattr(zipfile.ZipInfo, 'compress_level') else (6,)
    for level in levels:
        specs = (
            (name, columns,
             store._db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')
             if fallback is None else ([row[column] for column in columns] for row in fallback))
            for name, columns, fallback in readers
        )
        if legacy_stream:
            return _encode_legacy_stream(
                specs, manifests=manifests, algorithm_version=ALGORITHM_VERSION,
                created_at_utc=created_at, outer_limit=outer_limit, cancel_check=check,
            )
        try:
            return encode_zip_tables(
                specs, format_name=FORMAT, version=VERSION, algorithm_version=ALGORITHM_VERSION,
                created_at_utc=created_at, outer_limit=outer_limit, cancel_check=check, table_level=level,
            )
        except _ArchiveTooLarge:
            if level == 6:
                raise
            check()


def _encode_legacy_stream(specs, *, manifests, algorithm_version, created_at_utc, outer_limit, cancel_check):
    check = cancel_check
    header = {'format': FORMAT, 'version': VERSION, 'algorithm_version': algorithm_version,
              'created_at_utc': created_at_utc, 'tables': manifests}
    output, pending, digest = BytesIO(), bytearray(), hashlib.sha256()
    blocks, expanded = 0, 0

    def emit(value):
        encoded = _json(value).encode('utf-8') + b'\n'
        if output.tell() + len(encoded) > outer_limit:
            raise ValueError('压缩学习备份超过文件大小限制（64 MiB）。')
        output.write(encoded)

    def flush(raw):
        nonlocal blocks, expanded
        check()
        expanded += len(raw)
        if expanded > EXPANDED_LIMIT:
            raise ValueError('备份超过分阶段恢复的磁盘数据上限（1 GiB）。')
        digest.update(raw)
        emit({'block': blocks, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
              'data': base64.b64encode(zlib.compress(raw, 6)).decode('ascii')})
        blocks += 1

    emit(header)
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    for _name, _columns, rows in specs:
        for index, row in enumerate(rows):
            if index % 256 == 0:
                check()
            if (_name in ('learning_question', 'learning_content', 'app_setting')
                    and needs_sentence_reader(_name, dict(zip(_columns, row)))):
                raise ValueError('句中读选记录需要完整的 ZIP 备份。')
            row_bytes = 0
            for part in encoder.iterencode(list(row)):
                for start in range(0, len(part), BLOCK // 4):
                    chunk = part[start:start + BLOCK // 4].encode('utf-8')
                    row_bytes += len(chunk)
                    if row_bytes > ROW_LIMIT:
                        raise ValueError('备份单行超过安全解码上限。')
                    pending.extend(chunk)
                    while len(pending) >= BLOCK:
                        flush(bytes(pending[:BLOCK]))
                        del pending[:BLOCK]
            pending.extend(b'\n')
    if pending:
        flush(bytes(pending))
    emit({'end': True, 'blocks': blocks, 'bytes': expanded, 'sha256': digest.hexdigest()})
    return output.getvalue()


class DiskRows(list):
    """Repeatable row-list contract without retaining historical row objects."""
    def __init__(self, owner, name, count, raw=False):
        self.owner, self.name, self.count, self.raw = owner, name, count, raw
    def __len__(self):
        return self.count
    def __iter__(self):
        if self.raw:
            columns = self.owner.columns[self.name]
            for row in self.owner.db.execute('SELECT value FROM row_data WHERE name=? ORDER BY seq', (self.name,)):
                value = _load(row[0])
                if not isinstance(value, list) or len(value) != len(columns):
                    raise ValueError('备份分块行字段数量不匹配。')
                yield dict(zip(columns, value))
        else:
            for row in self.owner.db.execute('SELECT * FROM ' + self.name + ' ORDER BY rowid'):
                yield dict(row)
    def __getitem__(self, index):
        if type(index) is not int or not 0 <= index < self.count:
            raise IndexError(index)
        if self.raw:
            row = self.owner.db.execute('SELECT value FROM row_data WHERE name=? AND seq=?', (self.name, index)).fetchone()
            return dict(zip(self.owner.columns[self.name], _load(row[0])))
        row = self.owner.db.execute('SELECT * FROM ' + self.name + ' ORDER BY rowid LIMIT 1 OFFSET ?', (index,)).fetchone()
        return dict(row)
    def __eq__(self, other):
        if not isinstance(other, (list, tuple, DiskRows)):
            return NotImplemented
        return len(self) == len(other) and all(left == right for left, right in zip(self, other))
    def __ne__(self, other):
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result


class DiskTables(dict):
    def __init__(self, directory):
        from .backup_stage import StageOwner
        super().__init__()
        self.temporary = StageOwner(directory)
        self.db = None
        try:
            # Tables and row views form a GC cycle. An unreachable staging
            # connection may be finalized by a different Python thread; only
            # that private connection permits cross-thread cleanup. Live
            # learner connections remain owned by their worker thread.
            self.db = sqlite3.connect(str(Path(self.temporary.name) / 'stage.sqlite3'),
                                      check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            self.db.execute('PRAGMA cache_size=-4096')
            self.db.execute('PRAGMA temp_store=FILE')
        except BaseException:
            if self.db is not None:
                self.db.close()
            self.temporary.cleanup()
            raise
        self.columns = {}
        # QA readers may retain only tables after their payload header dies.
        # The finalizer owns resources, never a bound self/row-view cycle.
        self.finalizer = weakref.finalize(self, self._cleanup, self.db, self.temporary)
    @staticmethod
    def _cleanup(db, temporary):
        db.close()
        temporary.cleanup()
    def populate(self, table_names):
        for name in table_names:
            self[name] = DiskRows(self, name, self.db.execute('SELECT count(*) FROM ' + name).fetchone()[0])
        return self
    def close(self):
        if self.db is not None:
            self.finalizer()
            self.db = None


def _safe_zip_member(info):
    name = info.filename
    if (not name or info.is_dir() or name.startswith('/') or '\\' in name or '\x00' in name
            or '..' in name.split('/') or ((info.external_attr >> 16) & 0o170000) == 0o120000
            or (info.flag_bits & 0x1) or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}):
        raise ValueError('备份 ZIP 包含不受支持或非法条目。')


def _read_bounded_member(archive, info, *, limit, check):
    out = bytearray()
    with archive.open(info, 'r') as stream:
        while True:
            check()
            chunk = stream.read(BLOCK)
            if not chunk:
                break
            out.extend(chunk)
            if len(out) > limit:
                raise ValueError('备份清单或条目超过安全上限。')
    return bytes(out)


def _decode_zip(data, store, *, outer_limit, cancel_check=None):
    check = cancel_check or (lambda: None)
    check()
    tables = DiskTables(store.data_dir)
    try:
        tables.db.execute('CREATE TABLE row_data(name TEXT,seq INTEGER,value TEXT,PRIMARY KEY(name,seq))')
        try:
            archive_cm = zipfile.ZipFile(BytesIO(data), 'r')
        except zipfile.BadZipFile as exc:
            raise ValueError('学习备份 ZIP 文件损坏。') from exc
        with archive_cm as archive:
            infos = archive.infolist()
            by_name = {}
            for info in infos:
                _safe_zip_member(info)
                if info.filename in by_name:
                    raise ValueError('备份 ZIP 包含重复文件。')
                by_name[info.filename] = info
            if 'manifest.json' not in by_name:
                raise ValueError('备份 ZIP 缺少 manifest.json。')
            manifest_raw = _read_bounded_member(archive, by_name['manifest.json'], limit=1024 * 1024, check=check)
            expanded = len(manifest_raw)
            if expanded > EXPANDED_LIMIT:
                raise ValueError('备份超过分阶段恢复的磁盘数据上限（1 GiB）。')
            manifest = _load(manifest_raw.decode('utf-8'))
            if isinstance(manifest, dict) and manifest.get('format') == SCOPED_EXPORT_FORMAT:
                raise ValueError('这是按范围导出的学习记录（仅用于查看与分析），不能直接覆盖恢复；如需恢复请导入完整学习备份。')
            if isinstance(manifest, dict) and manifest.get('requires_question_kind') == SENTENCE_BACKUP_KIND:
                tables.requires_sentence = True
                del manifest['requires_question_kind']
            if (not isinstance(manifest, dict)
                    or set(manifest) != {'format', 'version', 'container', 'algorithm_version', 'created_at_utc', 'tables'}
                    or manifest['format'] != FORMAT
                    or type(manifest['version']) is not int or manifest['version'] != VERSION
                    or manifest['container'] != ZIP_CONTAINER
                    or not isinstance(manifest['tables'], list)):
                raise ValueError('备份 ZIP 清单头无效。')
            manifests = manifest['tables']
            expected_names = names()
            if len(manifests) != len(expected_names):
                raise ValueError('备份 ZIP 数据表不完整。')
            expected_files = {'manifest.json'}
            for expected, entry in zip(expected_names, manifests):
                file_name = 'tables/' + expected + '.json'
                if (not isinstance(entry, dict)
                        or set(entry) != {'name', 'file', 'columns', 'rows', 'bytes', 'sha256'}
                        or entry['name'] != expected or entry['file'] != file_name
                        or not isinstance(entry['columns'], list) or not entry['columns']
                        or any(not isinstance(column, str) for column in entry['columns'])
                        or len(set(entry['columns'])) != len(entry['columns'])
                        or type(entry['rows']) is not int or not 0 <= entry['rows'] <= TABLE_ROW_LIMIT
                        or type(entry['bytes']) is not int or not 0 <= entry['bytes'] <= EXPANDED_LIMIT
                        or not isinstance(entry['sha256'], str) or len(entry['sha256']) != 64
                        or any(ch not in _HEX64 for ch in entry['sha256'])):
                    raise ValueError('备份 ZIP 表声明无效。')
                expected_files.add(file_name)
                tables.columns[expected] = entry['columns']
                tables[expected] = DiskRows(tables, expected, entry['rows'], raw=True)
            if set(by_name) != expected_files:
                raise ValueError('备份 ZIP 文件清单不匹配。')
            # Reject oversized backups before staging rows. Keep counting actual bytes below.
            if expanded + sum(entry['bytes'] for entry in manifests) > EXPANDED_LIMIT:
                raise ValueError('备份超过分阶段恢复的磁盘数据上限（1 GiB）。')

            for entry in manifests:
                check()
                name = entry['name']
                columns = entry['columns']
                column_set = set(columns)
                expected_rows = entry['rows']
                expected_bytes = entry['bytes']
                expected_sha = entry['sha256']
                info = by_name[entry['file']]
                digest = hashlib.sha256()
                file_bytes = 0
                row_index = 0

                def accept_row(obj):
                    nonlocal row_index
                    if not isinstance(obj, dict) or len(obj) != len(columns) or set(obj) != column_set:
                        raise ValueError('备份 ZIP 行字段与声明不匹配。')
                    if row_index >= expected_rows:
                        raise ValueError('备份 ZIP 包含多余数据行。')
                    encoded_row = _json([obj[c] for c in columns])
                    if len(encoded_row.encode('utf-8')) > ROW_LIMIT:
                        raise ValueError('备份单行超过安全解码上限。')
                    tables.db.execute('INSERT INTO row_data VALUES(?,?,?)', (name, row_index, encoded_row))
                    row_index += 1

                # Stream-parse JSON array: supports both newline-delimited array rows and compact single-line JSON arrays.
                pending = bytearray()
                started = False
                ended = False
                expect_more = None  # None before first row; True after trailing comma; False after final row without comma
                with archive.open(info, 'r') as stream:
                    while True:
                        check()
                        chunk = stream.read(BLOCK)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        expanded += len(chunk)
                        if expanded > EXPANDED_LIMIT:
                            raise ValueError('备份超过分阶段恢复的磁盘数据上限（1 GiB）。')
                        if file_bytes > expected_bytes:
                            raise ValueError('备份 ZIP 文件大小超出清单声明。')
                        digest.update(chunk)
                        pending.extend(chunk)
                        while True:
                            nl = pending.find(b'\n')
                            if nl < 0:
                                break
                            line = bytes(pending[:nl]).strip()
                            del pending[:nl + 1]
                            if not line:
                                continue
                            if ended:
                                raise ValueError('备份 ZIP 表 JSON 末尾包含多余内容。')
                            if not started:
                                if line == b'[]':
                                    started = True
                                    ended = True
                                    continue
                                if line == b'[':
                                    started = True
                                    continue
                                # Compact single-line array on one line (e.g. [{"a":1}]).
                                parsed = _load(line.decode('utf-8'))
                                if not isinstance(parsed, list):
                                    raise ValueError('备份 ZIP 表文件必须是 JSON 数组。')
                                for item in parsed:
                                    accept_row(item)
                                started = True
                                ended = True
                                continue
                            if line == b']':
                                if expect_more is True:
                                    raise ValueError('备份 ZIP 表 JSON 含多余逗号。')
                                ended = True
                                continue
                            if expect_more is False:
                                raise ValueError('备份 ZIP 表 JSON 缺少逗号分隔。')
                            has_comma = line.endswith(b',')
                            body = line[:-1].rstrip() if has_comma else line
                            if len(body) > ROW_LIMIT:
                                raise ValueError('备份单行超过安全解码上限。')
                            accept_row(_load(body.decode('utf-8')))
                            expect_more = has_comma
                        if len(pending) > ROW_LIMIT:
                            raise ValueError('备份单行超过安全解码上限。')
                tail = bytes(pending).strip()
                if tail:
                    if ended:
                        raise ValueError('备份 ZIP 表 JSON 末尾包含多余内容。')
                    if not started:
                        parsed = _load(tail.decode('utf-8'))
                        if not isinstance(parsed, list):
                            raise ValueError('备份 ZIP 表文件必须是 JSON 数组。')
                        for item in parsed:
                            accept_row(item)
                        started = True
                        ended = True
                    elif tail == b']':
                        if expect_more is True:
                            raise ValueError('备份 ZIP 表 JSON 含多余逗号。')
                        ended = True
                    else:
                        raise ValueError('备份 ZIP 表 JSON 被截断。')
                if not started or not ended:
                    raise ValueError('备份 ZIP 表 JSON 不完整。')
                if file_bytes != expected_bytes or digest.hexdigest() != expected_sha or row_index != expected_rows:
                    raise ValueError('备份 ZIP 内容、行数或摘要不一致。')
        tables.db.commit()
        return {
            'format': FORMAT,
            'version': VERSION,
            'algorithm_version': manifest['algorithm_version'],
            'created_at_utc': manifest['created_at_utc'],
            'tables': tables,
        }
    except (zipfile.BadZipFile, UnicodeError, zlib.error, RecursionError) as exc:
        tables.close()
        raise ValueError('学习备份 ZIP 损坏。') from exc
    except (ValueError, TypeError, KeyError, sqlite3.Error):
        tables.close()
        raise
    except BaseException:
        tables.close()
        raise


def decode(data, store, *, outer_limit, cancel_check=None):
    """Check every archive member or legacy stream block before semantic preflight."""
    if type(data) is not bytes or not 0 < len(data) <= outer_limit:
        raise ValueError('请选择 64 MiB 以内的学习记录备份文件（ZIP 或 JSON）。')
    if is_zip_archive(data):
        return _decode_zip(data, store, outer_limit=outer_limit, cancel_check=cancel_check)
    return _decode_stream(data, store, outer_limit=outer_limit, cancel_check=cancel_check)


def _decode_stream(data, store, *, outer_limit, cancel_check=None):
    check = cancel_check or (lambda: None)
    check()
    tables = DiskTables(store.data_dir)
    try:
        tables.db.execute('CREATE TABLE row_data(name TEXT,seq INTEGER,value TEXT,PRIMARY KEY(name,seq))')
        source = BytesIO(data)
        header_line = source.readline(1024 * 1024 + 1)
        if len(header_line) > 1024 * 1024:
            raise ValueError('备份分块头过大。')
        header = _load(header_line)
        if (not isinstance(header, dict) or set(header) != {'format','version','algorithm_version','created_at_utc','tables'}
                or header['format'] != FORMAT or type(header['version']) is not int or header['version'] != VERSION
                or not isinstance(header['tables'], list)):
            raise ValueError('备份分块头无效。')
        manifests = header['tables']
        if len(manifests) != len(names()):
            raise ValueError('备份分块表不完整。')
        for expected, manifest in zip(names(), manifests):
            if (not isinstance(manifest, dict) or set(manifest) != {'name','columns','rows'}
                    or manifest['name'] != expected or not isinstance(manifest['columns'], list)
                    or not manifest['columns'] or any(not isinstance(column, str) for column in manifest['columns'])
                    or len(set(manifest['columns'])) != len(manifest['columns'])
                    or type(manifest['rows']) is not int or not 0 <= manifest['rows'] <= TABLE_ROW_LIMIT):
                raise ValueError('备份分块表声明无效。')
            tables.columns[expected] = manifest['columns']
            tables[expected] = DiskRows(tables, expected, manifest['rows'], raw=True)
        pending, digest = bytearray(), hashlib.sha256()
        blocks = expanded = table_index = row_index = 0

        def accept(line):
            nonlocal table_index, row_index
            while table_index < len(manifests) and row_index == manifests[table_index]['rows']:
                table_index += 1
                row_index = 0
            if table_index == len(manifests):
                raise ValueError('备份分块包含多余行。')
            if len(line) > ROW_LIMIT:
                raise ValueError('备份单行超过安全解码上限。')
            # JSON/type/column validation is repeated through the semantic
            # preflight adapter; a transport only stores inert UTF-8 here.
            text = line.decode('utf-8')
            tables.db.execute('INSERT INTO row_data VALUES(?,?,?)',
                (manifests[table_index]['name'], row_index, text))
            row_index += 1

        while True:
            check()
            line = source.readline(2 * BLOCK + 4096)
            if not line or not line.endswith(b'\n') or len(line) > 2 * BLOCK + 4095:
                raise ValueError('备份分块缺失、截断或过大。')
            block = _load(line)
            if isinstance(block, dict) and 'end' in block:
                if (set(block) != {'end','blocks','bytes','sha256'} or block['end'] is not True
                        or type(block['blocks']) is not int or block['blocks'] != blocks
                        or type(block['bytes']) is not int or block['bytes'] != expanded
                        or block['sha256'] != digest.hexdigest() or pending or source.read(1)):
                    raise ValueError('备份分块结束校验不一致。')
                while table_index < len(manifests) and row_index == manifests[table_index]['rows']:
                    table_index += 1
                    row_index = 0
                if table_index != len(manifests):
                    raise ValueError('备份分块缺少数据行。')
                break
            if (not isinstance(block, dict) or set(block) != {'block','bytes','sha256','data'}
                    or type(block['block']) is not int or block['block'] != blocks
                    or type(block['bytes']) is not int or not 0 < block['bytes'] <= BLOCK
                    or not isinstance(block['data'], str) or not isinstance(block['sha256'], str)):
                raise ValueError('备份分块顺序或字段无效。')
            compressed = base64.b64decode(block['data'], validate=True)
            codec = zlib.decompressobj()
            raw = codec.decompress(compressed, block['bytes'] + 1)
            if (len(raw) != block['bytes'] or not codec.eof or codec.unused_data or codec.unconsumed_tail
                    or hashlib.sha256(raw).hexdigest() != block['sha256']):
                raise ValueError('备份分块内容、长度或摘要不一致。')
            expanded += len(raw)
            if expanded > EXPANDED_LIMIT:
                raise ValueError('备份超过分阶段恢复的磁盘数据上限（1 GiB）。')
            digest.update(raw)
            blocks += 1
            pending.extend(raw)
            start = 0
            while (end := pending.find(b'\n', start)) >= 0:
                accept(pending[start:end])
                start = end + 1
            if start:
                del pending[:start]
            if len(pending) > ROW_LIMIT:
                raise ValueError('备份单行超过安全解码上限。')
        tables.db.commit()
        return {'format': FORMAT, 'version': VERSION,
            'algorithm_version': header['algorithm_version'], 'created_at_utc': header['created_at_utc'], 'tables': tables}
    except (UnicodeError, zlib.error, RecursionError) as exc:
        tables.close()
        raise ValueError('学习备份分块损坏。') from exc
    except (ValueError, TypeError, KeyError, sqlite3.Error):
        tables.close()
        raise
    except BaseException:
        tables.close()
        raise


class QuestionIndex:
    """Validated normalized snapshots with indexed lookup and no giant array."""
    def __init__(self, db, session_id, validator, cancel_check=None):
        from .domain import session_practice_lane
        self.db, self.session_id = db, session_id
        check = cancel_check or (lambda: None)
        self.count = 0
        for row in db.execute('SELECT question_index,snapshot_json FROM session_question WHERE session_id=? ORDER BY question_index', (session_id,)):
            if self.count % 256 == 0:
                check()
            if type(row[0]) is not int or row[0] != self.count:
                raise ValueError('题目索引必须连续且从零开始。')
            validator('[' + row[1] + ']')
            self.count += 1
        session_practice_lane(self)
    def __len__(self):
        return self.count
    def __iter__(self):
        for row in self.db.execute('SELECT snapshot_json FROM session_question WHERE session_id=? ORDER BY question_index', (self.session_id,)):
            yield _load(row[0])
    def __getitem__(self, index):
        if type(index) is not int or not 0 <= index < self.count:
            raise IndexError(index)
        row = self.db.execute('SELECT snapshot_json FROM session_question WHERE session_id=? AND question_index=?', (self.session_id, index)).fetchone()
        if row is None:
            raise IndexError(index)
        return _load(row[0])


class RowIndex(Mapping):
    """Cross-table references use existing primary indexes, not an event map."""
    def __init__(self, db, table, key):
        self.db, self.table, self.key = db, table, key
    def __len__(self):
        return self.db.execute('SELECT count(*) FROM ' + self.table).fetchone()[0]
    def __iter__(self):
        for row in self.db.execute('SELECT ' + self.key + ' FROM ' + self.table):
            yield row[0]
    def __getitem__(self, value):
        row = self.db.execute('SELECT * FROM ' + self.table + ' WHERE ' + self.key + '=?', (value,)).fetchone()
        if row is None:
            raise KeyError(value)
        return dict(row)
