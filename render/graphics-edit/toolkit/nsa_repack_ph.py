#!/usr/bin/env python3
"""Princess-Holiday-aware NSA archive parser, repacker, and validator.

Princess Holiday starts its script with ``ns2``.  In ONScripter-Yuri this
means that NSA tables start after one leading padding byte.  The stored NSA
base offset excludes that byte, while absolute payload positions include it:

    byte 0      padding (00 for Princess Holiday)
    byte 1      u16be file-count, u32be stored-base
    ...         NUL-terminated cp932 name, type byte,
                u32be payload-offset-relative-to-base,
                u32be compressed-length, u32be original-length
    base+1      first payload byte when the first relative offset is zero

This module is deliberately separate from tools/nsa_archive.py and
tools/nsa_repack.py, whose byte-zero table assumptions are correct for other
games but unsafe for Princess Holiday.

Normal use:
    python3 tools/nsa_repack_ph.py original.nsa patched.nsa mapping.json

Round-trip proof (writes only temporary files):
    python3 tools/nsa_repack_ph.py --verify-only original.nsa

``mapping.json`` is a JSON object mapping exact archive entry names to
replacement file paths.  Relative replacement paths are resolved relative to
the mapping file.  Entry-name matching is exact and cp932-preserving; the
engine's case-folding lookup is intentionally not used for patch authoring
because silently changing the wrong similarly named entry would be worse than
rejecting the mapping.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

CHUNK_SIZE = 1024 * 1024
UINT32_MAX = 0xFFFFFFFF


class NsaFormatError(ValueError):
    """Raised when an NSA archive or replacement mapping is invalid."""


class ValidationFailure(RuntimeError):
    """Raised when the round-trip validation proof fails."""

    def __init__(self, message: str, report: Optional[dict] = None):
        super().__init__(message)
        self.report = report


@dataclass(frozen=True)
class NsaEntry:
    """One parsed NSA table entry.

    ``relative_offset`` is the exact u32 stored in the table.  ``absolute_offset``
    is ``nsa_offset + stored_base + relative_offset``, the byte position used by
    ONScripter-Yuri when reading payload data.
    """

    index: int
    raw_name: bytes
    name: str
    compression_type: int
    relative_offset: int
    compressed_length: int
    original_length: int
    absolute_offset: int
    record_table_offset: int
    record_table_end: int
    relative_offset_field_table_offset: int
    compressed_length_field_table_offset: int
    original_length_field_table_offset: int

    @property
    def payload_end(self) -> int:
        return self.absolute_offset + self.compressed_length


@dataclass(frozen=True)
class NsaArchive:
    path: Path
    nsa_offset: int
    padding: bytes
    stored_base: int
    data_base: int
    table_start: int
    table_end: int
    table_bytes: bytes
    entries: Tuple[NsaEntry, ...]
    file_size: int

    @property
    def table_length(self) -> int:
        return self.table_end - self.table_start

    @property
    def entry_count(self) -> int:
        return len(self.entries)

    def compression_type_counts(self) -> Counter:
        return Counter(entry.compression_type for entry in self.entries)

    def read_entry_data(self, entry: NsaEntry) -> bytes:
        with self.path.open('rb') as fh:
            fh.seek(entry.absolute_offset)
            return _read_exact(fh, entry.compressed_length, f'payload for {entry.name!r}')


@dataclass(frozen=True)
class Replacement:
    key: str
    data: bytes
    source_path: Optional[Path] = None


@dataclass(frozen=True)
class OutputEntryPlan:
    source: NsaEntry
    replacement: Optional[Replacement]
    compression_type: int
    relative_offset: int
    compressed_length: int
    original_length: int

    @property
    def substituted(self) -> bool:
        return self.replacement is not None


@dataclass(frozen=True)
class RepackResult:
    input_path: Path
    output_path: Path
    entry_count: int
    substitution_count: int
    substituted_names: Tuple[str, ...]
    nsa_offset: int
    stored_base: int
    data_base: int
    output_size: int
    output_sha256: str


def _read_exact(fh: BinaryIO, size: int, description: str) -> bytes:
    data = fh.read(size)
    if len(data) != size:
        raise NsaFormatError(
            f'truncated {description}: wanted {size} bytes, got {len(data)}'
        )
    return data


def _decode_cp932_name(raw_name: bytes, index: int) -> str:
    try:
        name = raw_name.decode('cp932')
    except UnicodeDecodeError as exc:
        raise NsaFormatError(
            f'entry {index} name is not valid cp932: {raw_name.hex()}'
        ) from exc
    try:
        round_trip = name.encode('cp932')
    except UnicodeEncodeError as exc:
        raise NsaFormatError(
            f'entry {index} cp932 name does not round-trip: {raw_name.hex()}'
        ) from exc
    if round_trip != raw_name:
        raise NsaFormatError(
            f'entry {index} cp932 name is not byte-stable: {raw_name.hex()}'
        )
    return name


def parse_nsa_archive(path: os.PathLike | str, nsa_offset: int = 1) -> NsaArchive:
    """Parse an NSA table at ``path + nsa_offset`` and validate payload bounds.

    The parser extracts every table field, preserves the exact cp932 name bytes,
    and records table-field byte positions so validation can distinguish real
    table-layout changes from legitimate offset changes.
    """

    archive_path = Path(path)
    if nsa_offset < 0:
        raise NsaFormatError(f'nsa_offset must be non-negative, got {nsa_offset}')
    try:
        file_size = archive_path.stat().st_size
    except OSError as exc:
        raise NsaFormatError(f'cannot stat NSA archive {archive_path}: {exc}') from exc
    if file_size < nsa_offset + 6:
        raise NsaFormatError(
            f'{archive_path} is too small for an NSA table at offset {nsa_offset}'
        )

    entries: List[NsaEntry] = []
    with archive_path.open('rb') as fh:
        padding = _read_exact(fh, nsa_offset, 'NSA leading padding')
        table_start = fh.tell()
        header = _read_exact(fh, 6, 'NSA count/base header')
        entry_count, stored_base = struct.unpack('>HI', header)

        for index in range(entry_count):
            record_table_offset = fh.tell() - table_start
            raw = bytearray()
            while True:
                ch = fh.read(1)
                if not ch:
                    raise NsaFormatError(
                        f'truncated entry {index} name in {archive_path}'
                    )
                if ch == b'\x00':
                    break
                raw += ch
                if len(raw) > 4096:
                    raise NsaFormatError(
                        f'entry {index} name exceeds 4096 bytes; table offset is probably wrong'
                    )
            raw_name = bytes(raw)
            if not raw_name:
                raise NsaFormatError(f'entry {index} has an empty name')
            name = _decode_cp932_name(raw_name, index)

            compression_type = _read_exact(
                fh, 1, f'compression type for entry {index}'
            )[0]
            relative_offset_field_table_offset = fh.tell() - table_start
            numbers = _read_exact(fh, 12, f'offset/length triple for entry {index}')
            relative_offset, compressed_length, original_length = struct.unpack(
                '>III', numbers
            )
            record_table_end = fh.tell() - table_start
            data_base = nsa_offset + stored_base
            absolute_offset = data_base + relative_offset
            payload_end = absolute_offset + compressed_length
            if payload_end > file_size:
                raise NsaFormatError(
                    f'entry {index} ({name!r}) payload is out of bounds: '
                    f'end {payload_end}, file size {file_size}'
                )
            entries.append(NsaEntry(
                index=index,
                raw_name=raw_name,
                name=name,
                compression_type=compression_type,
                relative_offset=relative_offset,
                compressed_length=compressed_length,
                original_length=original_length,
                absolute_offset=absolute_offset,
                record_table_offset=record_table_offset,
                record_table_end=record_table_end,
                relative_offset_field_table_offset=relative_offset_field_table_offset,
                compressed_length_field_table_offset=relative_offset_field_table_offset + 4,
                original_length_field_table_offset=relative_offset_field_table_offset + 8,
            ))

        table_end = fh.tell()
        data_base = nsa_offset + stored_base
        if data_base < table_end:
            raise NsaFormatError(
                f'{archive_path} base points inside the table: table end {table_end}, '
                f'data base {data_base}; wrong NSA offset?'
            )
        if data_base > file_size:
            raise NsaFormatError(
                f'{archive_path} base starts beyond end of file: data base {data_base}, '
                f'file size {file_size}; wrong NSA offset?'
            )
        fh.seek(table_start)
        table_bytes = _read_exact(fh, table_end - table_start, 'NSA table bytes')

    return NsaArchive(
        path=archive_path,
        nsa_offset=nsa_offset,
        padding=padding,
        stored_base=stored_base,
        data_base=data_base,
        table_start=table_start,
        table_end=table_end,
        table_bytes=table_bytes,
        entries=tuple(entries),
        file_size=file_size,
    )


def _copy_region(
    source: BinaryIO,
    destination: BinaryIO,
    offset: int,
    length: int,
    hasher=None,
) -> None:
    source.seek(offset)
    remaining = length
    while remaining:
        chunk = source.read(min(CHUNK_SIZE, remaining))
        if not chunk:
            raise NsaFormatError(
                f'unexpected end of input while copying payload at offset {offset}'
            )
        destination.write(chunk)
        if hasher is not None:
            hasher.update(chunk)
        remaining -= len(chunk)


def hash_file(path: os.PathLike | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def hash_entry_data(fh: BinaryIO, entry: NsaEntry) -> str:
    digest = hashlib.sha256()
    fh.seek(entry.absolute_offset)
    remaining = entry.compressed_length
    while remaining:
        chunk = fh.read(min(CHUNK_SIZE, remaining))
        if not chunk:
            raise NsaFormatError(
                f'unexpected end of archive while hashing {entry.name!r}'
            )
        digest.update(chunk)
        remaining -= len(chunk)
    return digest.hexdigest()


def read_entry_data(fh: BinaryIO, entry: NsaEntry) -> bytes:
    fh.seek(entry.absolute_offset)
    return _read_exact(fh, entry.compressed_length, f'payload for {entry.name!r}')


def load_mapping(mapping_path: os.PathLike | str) -> Dict[bytes, Replacement]:
    """Load an exact-entry-name replacement mapping.

    Keys are Unicode entry names encoded as cp932 before matching the archive's
    raw table bytes.  Values are file paths; relative paths are interpreted
    relative to the JSON file, not the caller's working directory.
    """

    json_path = Path(mapping_path)
    try:
        document = json.loads(json_path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise NsaFormatError(f'invalid mapping JSON {json_path}: {exc}') from exc
    except OSError as exc:
        raise NsaFormatError(f'cannot read mapping JSON {json_path}: {exc}') from exc
    if not isinstance(document, dict):
        raise NsaFormatError(f'mapping JSON {json_path} must contain a JSON object')

    replacements: Dict[bytes, Replacement] = {}
    for key, value in document.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise NsaFormatError(
                'mapping JSON must have string entry-name keys and string file-path values'
            )
        try:
            raw_key = key.encode('cp932')
        except UnicodeEncodeError as exc:
            raise NsaFormatError(f'mapping key {key!r} cannot be encoded as cp932') from exc
        if b'\x00' in raw_key:
            raise NsaFormatError(f'mapping key {key!r} contains a NUL byte')
        if raw_key in replacements:
            raise NsaFormatError(
                f'multiple mapping keys encode to the same cp932 bytes as {key!r}'
            )
        replacement_path = Path(value).expanduser()
        if not replacement_path.is_absolute():
            replacement_path = json_path.parent / replacement_path
        try:
            data = replacement_path.read_bytes()
        except OSError as exc:
            raise NsaFormatError(
                f'cannot read replacement for {key!r} at {replacement_path}: {exc}'
            ) from exc
        if len(data) > UINT32_MAX:
            raise NsaFormatError(
                f'replacement for {key!r} is too large for a u32 NSA length'
            )
        replacements[raw_key] = Replacement(key=key, data=data, source_path=replacement_path)
    return replacements


def _prepare_plans(
    archive: NsaArchive,
    replacements: Mapping[bytes, Replacement],
) -> Tuple[OutputEntryPlan, ...]:
    raw_name_counts = Counter(entry.raw_name for entry in archive.entries)
    by_raw_name = {}
    for entry in archive.entries:
        by_raw_name.setdefault(entry.raw_name, []).append(entry)

    unknown = []
    ambiguous = []
    compressed_substitutions = []
    for raw_key, replacement in replacements.items():
        count = raw_name_counts.get(raw_key, 0)
        if count == 0:
            unknown.append(replacement.key)
        elif count > 1:
            ambiguous.append(replacement.key)
        else:
            entry = by_raw_name[raw_key][0]
            if entry.compression_type != 0:
                compressed_substitutions.append(
                    f'{replacement.key!r} (compression type {entry.compression_type})'
                )
    if unknown:
        shown = ', '.join(repr(name) for name in sorted(unknown)[:8])
        extra = '' if len(unknown) <= 8 else f' and {len(unknown) - 8} more'
        raise NsaFormatError(f'mapping entries are not present in the archive: {shown}{extra}')
    if ambiguous:
        shown = ', '.join(repr(name) for name in sorted(ambiguous)[:8])
        raise NsaFormatError(f'mapping entries are ambiguous because names repeat: {shown}')
    if compressed_substitutions:
        shown = ', '.join(compressed_substitutions[:8])
        raise NsaFormatError(
            'refusing to substitute compressed entries without a compressor: ' + shown
        )

    plans: List[OutputEntryPlan] = []
    cursor = 0
    for entry in archive.entries:
        replacement = replacements.get(entry.raw_name)
        if replacement is None:
            compression_type = entry.compression_type
            compressed_length = entry.compressed_length
            original_length = entry.original_length
        else:
            compression_type = 0
            compressed_length = len(replacement.data)
            original_length = len(replacement.data)
        plans.append(OutputEntryPlan(
            source=entry,
            replacement=replacement,
            compression_type=compression_type,
            relative_offset=cursor,
            compressed_length=compressed_length,
            original_length=original_length,
        ))
        cursor += compressed_length
    if cursor > UINT32_MAX:
        raise NsaFormatError('repacked payload is too large for u32 NSA offsets')
    return tuple(plans)


def _table_base_for_entries(entries: Iterable[NsaEntry]) -> int:
    base = 6
    for entry in entries:
        base += len(entry.raw_name) + 1 + 1 + 12
    return base


def _write_repacked(
    archive: NsaArchive,
    output_path: os.PathLike | str,
    replacements: Mapping[bytes, Replacement],
) -> RepackResult:
    """Write a canonical NSA using the input padding, names, order, and payloads."""

    output = Path(output_path)
    if os.path.realpath(archive.path) == os.path.realpath(output):
        raise NsaFormatError('refusing to repack an archive in place')
    try:
        if os.path.samefile(archive.path, output):
            raise NsaFormatError('refusing to repack an archive in place')
    except FileNotFoundError:
        pass

    plans = _prepare_plans(archive, replacements)
    stored_base = _table_base_for_entries(archive.entries)
    if stored_base > UINT32_MAX:
        raise NsaFormatError('repacked NSA table is too large for a u32 base')
    data_base = archive.nsa_offset + stored_base
    output.parent.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    temporary_name = None
    substituted_names = tuple(
        plan.source.name for plan in plans if plan.substituted
    )
    try:
        with archive.path.open('rb') as source:
            with tempfile.NamedTemporaryFile(
                mode='wb',
                prefix=output.name + '.',
                suffix='.tmp',
                dir=output.parent,
                delete=False,
            ) as destination:
                temporary_name = destination.name

                def write(data: bytes) -> None:
                    destination.write(data)
                    digest.update(data)

                write(archive.padding)
                write(struct.pack('>HI', len(plans), stored_base))
                for plan in plans:
                    entry = plan.source
                    write(entry.raw_name + b'\x00')
                    write(bytes([plan.compression_type]))
                    write(struct.pack(
                        '>III',
                        plan.relative_offset,
                        plan.compressed_length,
                        plan.original_length,
                    ))

                expected_header_end = archive.nsa_offset + stored_base
                if destination.tell() != expected_header_end:
                    raise AssertionError(
                        f'internal header-size error: wrote {destination.tell()}, '
                        f'expected {expected_header_end}'
                    )

                for plan in plans:
                    if plan.replacement is not None:
                        write(plan.replacement.data)
                    else:
                        entry = plan.source
                        _copy_region(
                            source,
                            destination,
                            entry.absolute_offset,
                            entry.compressed_length,
                            digest,
                        )
                destination.flush()
                os.fsync(destination.fileno())

        output_size = Path(temporary_name).stat().st_size
        os.replace(temporary_name, output)
        temporary_name = None
    except Exception:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
        raise

    return RepackResult(
        input_path=archive.path,
        output_path=output,
        entry_count=len(plans),
        substitution_count=len(substituted_names),
        substituted_names=substituted_names,
        nsa_offset=archive.nsa_offset,
        stored_base=stored_base,
        data_base=data_base,
        output_size=output_size,
        output_sha256=digest.hexdigest(),
    )


def repack_archive(
    input_path: os.PathLike | str,
    output_path: os.PathLike | str,
    mapping_path: Optional[os.PathLike | str] = None,
    nsa_offset: int = 1,
) -> RepackResult:
    """Repack ``input_path`` with replacements loaded from ``mapping_path``.

    Unmodified entries are copied byte-for-byte in original table-entry order.
    Output offsets are canonical cumulative offsets, so inputs with gaps or a
    non-contiguous original layout are normalized without changing the bytes
    returned for any entry.
    """

    archive = parse_nsa_archive(input_path, nsa_offset)
    replacements = load_mapping(mapping_path) if mapping_path is not None else {}
    return _write_repacked(archive, output_path, replacements)


def write_manifest(
    result: RepackResult,
    archive: NsaArchive,
    replacements: Mapping[bytes, Replacement],
    manifest_path: os.PathLike | str,
) -> Path:
    """Write a small JSON provenance manifest for a repacked archive."""

    substitutions = []
    for entry in archive.entries:
        replacement = replacements.get(entry.raw_name)
        if replacement is None:
            continue
        substitutions.append({
            'index': entry.index,
            'name': entry.name,
            'replacement_path': str(replacement.source_path) if replacement.source_path else None,
            'sha256': hashlib.sha256(replacement.data).hexdigest(),
            'size': len(replacement.data),
        })
    document = {
        'format': 'princess-holiday-nsa-repack-manifest',
        'version': 1,
        'input': {
            'path': str(result.input_path),
            'size': archive.file_size,
            'sha256': hash_file(result.input_path),
        },
        'output': {
            'path': str(result.output_path),
            'size': result.output_size,
            'sha256': result.output_sha256,
        },
        'nsa_offset': result.nsa_offset,
        'stored_base': result.stored_base,
        'data_base': result.data_base,
        'entry_count': result.entry_count,
        'substitution_count': result.substitution_count,
        'substitutions': substitutions,
    }
    path = Path(manifest_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    return path


def _canonical_layout_expected(archive: NsaArchive) -> bool:
    if archive.stored_base != archive.table_length:
        return False
    cursor = 0
    for entry in archive.entries:
        if entry.relative_offset != cursor:
            return False
        cursor += entry.compressed_length
    return archive.data_base + cursor == archive.file_size


def _canonical_output_errors(archive: NsaArchive) -> List[str]:
    errors = []
    expected_base = _table_base_for_entries(archive.entries)
    if archive.stored_base != expected_base:
        errors.append(
            f'repacked stored base is {archive.stored_base}, expected {expected_base}'
        )
    if archive.data_base != archive.nsa_offset + archive.stored_base:
        errors.append('repacked data base does not include the NSA offset correctly')
    cursor = 0
    bad_offsets = []
    for entry in archive.entries:
        if entry.relative_offset != cursor:
            bad_offsets.append(entry.name)
        cursor += entry.compressed_length
    if bad_offsets:
        errors.append(
            'repacked offsets are not canonical cumulative offsets for: '
            + ', '.join(repr(name) for name in bad_offsets[:5])
        )
    if archive.data_base + cursor != archive.file_size:
        errors.append(
            f'repacked payload end is {archive.data_base + cursor}, file size {archive.file_size}'
        )
    return errors


def _masked_table_bytes(
    archive: NsaArchive,
    length_indexes: Set[int],
    mask_base: bool = False,
) -> bytes:
    """Return table bytes with only legitimate variable numeric fields masked.

    Offset fields are always masked because canonical repacking can legitimately
    shift them.  Length/original-length fields are masked only for deliberate
    substitutions.  Names, NULs, compression bytes, count, entry order, and all
    unmasked numeric bytes remain byte-for-byte significant.
    """

    image = bytearray(archive.table_bytes)
    if mask_base:
        image[2:6] = b'\x00' * 4
    for entry in archive.entries:
        start = entry.relative_offset_field_table_offset
        image[start:start + 4] = b'\x00' * 4
        if entry.index in length_indexes:
            start = entry.compressed_length_field_table_offset
            image[start:start + 4] = b'\x00' * 4
            start = entry.original_length_field_table_offset
            image[start:start + 4] = b'\x00' * 4
    return bytes(image)


def _compare_table_layout(
    original: NsaArchive,
    rebuilt: NsaArchive,
    substituted_indexes: Set[int],
) -> Tuple[bool, bool, bool, List[str]]:
    """Compare tables, returning (exact, layout_match, base_masked, errors)."""

    errors = []
    if len(original.entries) != len(rebuilt.entries):
        errors.append(
            f'entry count changed: {len(original.entries)} -> {len(rebuilt.entries)}'
        )
        return False, False, False, errors

    for before, after in zip(original.entries, rebuilt.entries):
        if before.raw_name != after.raw_name:
            errors.append(
                f'entry {before.index} raw cp932 name changed: '
                f'{before.raw_name.hex()} -> {after.raw_name.hex()}'
            )
        if before.compression_type != after.compression_type:
            errors.append(
                f'entry {before.index} compression type changed: '
                f'{before.compression_type} -> {after.compression_type}'
            )
        if before.index not in substituted_indexes:
            if before.compressed_length != after.compressed_length:
                errors.append(
                    f'entry {before.index} compressed length changed without substitution'
                )
            if before.original_length != after.original_length:
                errors.append(
                    f'entry {before.index} original length changed without substitution'
                )

    original_base_canonical = original.stored_base == original.table_length
    rebuilt_base_canonical = rebuilt.stored_base == rebuilt.table_length
    mask_base = not (original_base_canonical and rebuilt_base_canonical)
    original_masked = _masked_table_bytes(original, substituted_indexes, mask_base)
    rebuilt_masked = _masked_table_bytes(rebuilt, substituted_indexes, mask_base)
    layout_match = original_masked == rebuilt_masked
    if not layout_match:
        errors.append(
            'table bytes differ outside legitimate offset/substituted-length fields'
        )
    exact = original.table_bytes == rebuilt.table_bytes
    return exact, layout_match, mask_base, errors


def _entry_hash_matches(
    original: NsaArchive,
    rebuilt: NsaArchive,
    skip_indexes: Set[int] = frozenset(),
) -> Tuple[int, int, List[str]]:
    matches = 0
    checked = 0
    mismatches = []
    with original.path.open('rb') as before_fh, rebuilt.path.open('rb') as after_fh:
        for before, after in zip(original.entries, rebuilt.entries):
            if before.index in skip_indexes:
                continue
            checked += 1
            before_hash = hash_entry_data(before_fh, before)
            after_hash = hash_entry_data(after_fh, after)
            if before_hash == after_hash:
                matches += 1
            elif len(mismatches) < 8:
                mismatches.append(
                    f'{before.name!r}: {before_hash} -> {after_hash}'
                )
    return matches, checked, mismatches


def _validate_zero_substitution(
    original: NsaArchive,
    output_path: Path,
    input_sha256: str,
) -> dict:
    result = _write_repacked(original, output_path, {})
    rebuilt = parse_nsa_archive(output_path, original.nsa_offset)
    errors = []
    errors.extend(_canonical_output_errors(rebuilt))

    if rebuilt.padding != original.padding:
        errors.append(
            f'leading padding changed: {original.padding.hex()} -> {rebuilt.padding.hex()}'
        )
    exact_table, layout_match, base_masked, table_errors = _compare_table_layout(
        original, rebuilt, set()
    )
    errors.extend(table_errors)

    matches, checked, mismatches = _entry_hash_matches(original, rebuilt)
    if mismatches:
        errors.append('zero-substitution payload hash mismatches: ' + '; '.join(mismatches))
    if checked != len(original.entries):
        errors.append(f'checked {checked} entries, expected {len(original.entries)}')

    shifted_offsets = sum(
        1 for before, after in zip(original.entries, rebuilt.entries)
        if before.relative_offset != after.relative_offset
    )
    original_canonical = _canonical_layout_expected(original)
    whole_file_identical = (
        result.output_size == original.file_size and result.output_sha256 == input_sha256
    )
    if original_canonical and not whole_file_identical:
        errors.append(
            'canonical input did not produce a byte-identical zero-substitution output'
        )

    report = {
        'output_path': str(output_path),
        'output_sha256': result.output_sha256,
        'payload_hash_matches': matches,
        'payload_hash_checked': checked,
        'table_exact': exact_table,
        'table_layout_match': layout_match,
        'table_base_masked': base_masked,
        'padding_preserved': rebuilt.padding == original.padding,
        'legitimate_offset_shifts': shifted_offsets,
        'original_canonical': original_canonical,
        'whole_file_identical': whole_file_identical,
        'errors': errors,
    }
    return report


def _validate_single_substitution(
    original: NsaArchive,
    output_path: Path,
) -> dict:
    raw_entries = [entry for entry in original.entries if entry.compression_type == 0]
    if not raw_entries:
        raise ValidationFailure('cannot run substitution proof: archive has no raw entries')
    victim = raw_entries[0]
    replacement_data = (
        b'Princess Holiday NSA validation replacement\n'
        + victim.raw_name
        + b'\n'
    )
    replacements = {
        victim.raw_name: Replacement(key=victim.name, data=replacement_data)
    }
    result = _write_repacked(original, output_path, replacements)
    rebuilt = parse_nsa_archive(output_path, original.nsa_offset)
    errors = []
    errors.extend(_canonical_output_errors(rebuilt))

    if rebuilt.padding != original.padding:
        errors.append('single-substitution output did not preserve leading padding')

    victim_after = rebuilt.entries[victim.index]
    with rebuilt.path.open('rb') as fh:
        readback = read_entry_data(fh, victim_after)
    readback_exact = readback == replacement_data
    if not readback_exact:
        errors.append(f'substituted entry {victim.name!r} did not read back exactly')
    if victim_after.compressed_length != len(replacement_data):
        errors.append('substituted compressed-length field is wrong')
    if victim_after.original_length != len(replacement_data):
        errors.append('substituted original-length field is wrong')
    if victim_after.compression_type != 0:
        errors.append('substituted entry is not written as raw compression type 0')

    substituted_indexes = {victim.index}
    exact_table, layout_match, base_masked, table_errors = _compare_table_layout(
        original, rebuilt, substituted_indexes
    )
    errors.extend(table_errors)

    matches, checked, mismatches = _entry_hash_matches(
        original, rebuilt, skip_indexes=substituted_indexes
    )
    if mismatches:
        errors.append('unmodified payload hash mismatches: ' + '; '.join(mismatches))
    expected_other_count = len(original.entries) - 1
    if checked != expected_other_count or matches != expected_other_count:
        errors.append(
            f'unmodified hash count is {matches}/{checked}, expected '
            f'{expected_other_count}/{expected_other_count}'
        )

    shifted_offsets = sum(
        1 for before, after in zip(original.entries, rebuilt.entries)
        if before.relative_offset != after.relative_offset
    )
    report = {
        'entry_name': victim.name,
        'entry_index': victim.index,
        'original_size': victim.compressed_length,
        'replacement_size': len(replacement_data),
        'replacement_sha256': hashlib.sha256(replacement_data).hexdigest(),
        'readback_sha256': hashlib.sha256(readback).hexdigest(),
        'readback_exact': readback_exact,
        'unmodified_hash_matches': matches,
        'unmodified_hash_checked': checked,
        'table_exact': exact_table,
        'table_layout_match': layout_match,
        'table_base_masked': base_masked,
        'padding_preserved': rebuilt.padding == original.padding,
        'legitimate_offset_shifts': shifted_offsets,
        'output_sha256': result.output_sha256,
        'errors': errors,
    }
    return report


def validate_round_trip(
    input_path: os.PathLike | str,
    nsa_offset: int = 1,
    workdir: Optional[os.PathLike | str] = None,
) -> dict:
    """Prove zero-substitution and one-substitution repack correctness.

    The proof writes temporary archives, parses them again, compares every
    payload SHA-256, checks exact cp932 names/order/compression bytes, verifies
    canonical output offsets, and compares table bytes while masking only the
    numeric fields that are legitimate to change.  Temporary files are removed
    before returning.
    """

    original = parse_nsa_archive(input_path, nsa_offset)
    input_sha256 = hash_file(original.path)
    with tempfile.TemporaryDirectory(
        prefix='nsa-ph-roundtrip-', dir=workdir
    ) as temp_dir:
        temp_root = Path(temp_dir)
        zero = _validate_zero_substitution(
            original, temp_root / 'zero-substitution.nsa', input_sha256
        )
        substitution = _validate_single_substitution(
            original, temp_root / 'one-substitution.nsa'
        )

    errors = list(zero['errors']) + list(substitution['errors'])
    report = {
        'input_path': str(original.path),
        'input_sha256': input_sha256,
        'file_size': original.file_size,
        'nsa_offset': original.nsa_offset,
        'padding_hex': original.padding.hex(),
        'stored_base': original.stored_base,
        'data_base': original.data_base,
        'table_length': original.table_length,
        'entry_count': len(original.entries),
        'compression_types': dict(sorted(original.compression_type_counts().items())),
        'zero_substitution': zero,
        'single_substitution': substitution,
        'passed': not errors,
        'errors': errors,
    }
    if errors:
        raise ValidationFailure(
            'NSA round-trip validation failed: ' + '; '.join(errors[:10]),
            report,
        )
    return report


def format_validation_report(report: Mapping[str, object]) -> str:
    zero = report['zero_substitution']
    substitution = report['single_substitution']
    compression_types = report['compression_types']
    lines = [
        'NSA round-trip validation: PASS',
        f"archive: {report['input_path']}",
        f"input sha256: {report['input_sha256']}",
        (
            f"format: entries={report['entry_count']} nsa_offset={report['nsa_offset']} "
            f"padding=0x{report['padding_hex']} stored_base={report['stored_base']} "
            f"data_base={report['data_base']} table_length={report['table_length']}"
        ),
        f"compression types: {compression_types}",
        'zero-substitution proof:',
        (
            f"  payload SHA-256 matches: {zero['payload_hash_matches']}/"
            f"{zero['payload_hash_checked']}"
        ),
        (
            f"  table byte comparison: exact={zero['table_exact']} "
            f"layout-match-except-legitimate-offsets={zero['table_layout_match']}"
        ),
        (
            f"  padding preserved: {zero['padding_preserved']}  "
            f"legitimate offset shifts: {zero['legitimate_offset_shifts']}  "
            f"whole-file identical: {zero['whole_file_identical']}"
        ),
        f"  zero-output sha256: {zero['output_sha256']}",
        'one-substitution proof:',
        (
            f"  substituted entry: {substitution['entry_name']} "
            f"({substitution['original_size']} -> {substitution['replacement_size']} bytes)"
        ),
        (
            f"  substituted readback exact: {substitution['readback_exact']}  "
            f"sha256: {substitution['readback_sha256']}"
        ),
        (
            f"  unmodified payload SHA-256 matches: "
            f"{substitution['unmodified_hash_matches']}/"
            f"{substitution['unmodified_hash_checked']}"
        ),
        (
            f"  table byte comparison: exact={substitution['table_exact']} "
            f"layout-match-except-legitimate-fields={substitution['table_layout_match']}  "
            f"legitimate offset shifts: {substitution['legitimate_offset_shifts']}"
        ),
        f"  substitution-output sha256: {substitution['output_sha256']}",
    ]
    return '\n'.join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            'Parse/repack Princess Holiday NSA archives using the ns2 one-byte '
            'table offset.  Normal mode requires input, output, and mapping JSON; '
            '--verify-only requires only the input archive.'
        )
    )
    parser.add_argument('input', help='input NSA archive')
    parser.add_argument('output', nargs='?', help='output NSA archive')
    parser.add_argument('mapping', nargs='?', help='JSON object of entry-name to replacement path')
    parser.add_argument(
        '--nsa-offset',
        type=int,
        default=1,
        help='number of leading padding bytes before the NSA table (default: 1)',
    )
    parser.add_argument(
        '--verify-only',
        action='store_true',
        help='run zero-substitution and one-substitution round-trip proofs using temporary files',
    )
    parser.add_argument(
        '--manifest',
        help='write a JSON provenance manifest for normal repack mode',
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.verify_only:
        if args.output is not None or args.mapping is not None:
            parser.error('--verify-only accepts only the input archive positional argument')
        try:
            report = validate_round_trip(args.input, args.nsa_offset)
        except (NsaFormatError, ValidationFailure, OSError) as exc:
            print(f'error: {exc}', file=sys.stderr)
            return 1
        print(format_validation_report(report))
        return 0

    if args.output is None or args.mapping is None:
        parser.error('normal repack mode requires input, output, and mapping JSON')

    try:
        archive = parse_nsa_archive(args.input, args.nsa_offset)
        replacements = load_mapping(args.mapping)
        result = _write_repacked(archive, args.output, replacements)
        if args.manifest:
            write_manifest(result, archive, replacements, args.manifest)
    except (NsaFormatError, OSError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 1

    type_counts = ', '.join(
        f'{compression_type}:{count}'
        for compression_type, count in sorted(archive.compression_type_counts().items())
    )
    print(
        f'repacked {result.entry_count} entries '
        f'({result.substitution_count} substitutions) -> {result.output_path}'
    )
    print(
        f'nsa_offset={result.nsa_offset} stored_base={result.stored_base} '
        f'data_base={result.data_base} compression_types={type_counts}'
    )
    if result.substituted_names:
        print('substituted: ' + ', '.join(result.substituted_names))
    print(f'output sha256: {result.output_sha256}')
    if args.manifest:
        print(f'manifest: {args.manifest}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
