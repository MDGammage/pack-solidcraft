"""A saved .solidcraft design, made the same bytes for the same script.

A .solidcraft file is a zip. solidcraft-cli writes, beside the design's history, a cache of the evaluated model
(cache/model.json, cache/bodies.bin). The cache records each feature's build time ("ms"), and whether it is written
at all depends on a background check, so two saves of one script differ. Two ways to make them the same:

- DROP_CACHE (MCS's, cad/3d/sclib.py): leave the cache out. git holds the history and not the bodies (0.53.0's cache
  made MCS's nine designs 28 MB); a design opened without it rebuilds from its timeline. The chosen way (Michael,
  2026-12-08).
- ZERO_TIMINGS (camdi-lab's, model/gen_model.py): keep the cache, set every "ms" to 0, and store cache/model.json
  uncompressed so the bytes do not hang on the machine's zlib. Kept so camdi-lab's committed model does not change
  when it moves to this pack; it moves to DROP_CACHE in a change of its own, and then this mode goes.

Both rewrite the zip by hand: every other entry keeps the CLI's compressed bytes and its date, so nothing hangs on the
zip library either. A design with nothing to change is left alone.
"""
import re
import struct
import zipfile
import zlib

DROP_CACHE = "drop-cache"
ZERO_TIMINGS = "zero-timings"
CACHE = ("cache/model.json", "cache/bodies.bin")
_MS = re.compile(rb'"ms":-?[0-9][0-9.eE+-]*')


class StableSaveError(Exception):
    pass


def _dos(dt):
    return (dt[3] << 11) | (dt[4] << 5) | (dt[5] // 2), ((dt[0] - 1980) << 9) | (dt[1] << 5) | dt[2]


def _rewrite(path, data, entries):
    """Write the zip of entries [(info, body, method, crc, size)] to path, as solidcraft-cli's own layout."""
    out, central = bytearray(), bytearray()
    for i, body, method, crc, size in entries:
        name = i.filename.encode("utf-8")
        dos_t, dos_d = _dos(i.date_time)
        offset = len(out)
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, method, dos_t, dos_d, crc, len(body), size,
                           len(name), 0) + name + body
        central += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, (i.create_system << 8) | i.create_version,
                               20, 0, method, dos_t, dos_d, crc, len(body), size, len(name), 0, 0, 0,
                               i.internal_attr, i.external_attr, offset) + name
    cd_at = len(out)
    out += central + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(central), cd_at, 0)
    with open(path, "wb") as f:
        f.write(bytes(out))


def _raw(data, i, path):
    if i.flag_bits & 0x08 or i.file_size >= 0xFFFFFFFF or i.compress_size >= 0xFFFFFFFF:
        raise StableSaveError("%s: %s is in a form this rewrite does not copy" % (path, i.filename))
    n, e = struct.unpack("<HH", data[i.header_offset + 26:i.header_offset + 30])
    start = i.header_offset + 30 + n + e
    return data[start:start + i.compress_size]


def stable_save(path, mode=DROP_CACHE):
    """Rewrite the saved design at path in place. Returns True when it changed the file."""
    if mode not in (DROP_CACHE, ZERO_TIMINGS):
        raise ValueError("mode must be %r or %r, not %r" % (DROP_CACHE, ZERO_TIMINGS, mode))
    with open(path, "rb") as f:
        data = f.read()
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        model = z.read("cache/model.json") if "cache/model.json" in z.namelist() else None
    if mode == DROP_CACHE:
        keep = [i for i in infos if i.filename not in CACHE]
        if len(keep) == len(infos):
            return False
        _rewrite(path, data, [(i, _raw(data, i, path), i.compress_type, i.CRC, i.file_size) for i in keep])
        return True
    if model is None:
        return False
    fixed = _MS.sub(b'"ms":0', model)
    if fixed == model:
        return False
    entries = []
    for i in infos:
        if i.filename == "cache/model.json":
            entries.append((i, fixed, zipfile.ZIP_STORED, zlib.crc32(fixed), len(fixed)))
        else:
            entries.append((i, _raw(data, i, path), i.compress_type, i.CRC, i.file_size))
    _rewrite(path, data, entries)
    return True
