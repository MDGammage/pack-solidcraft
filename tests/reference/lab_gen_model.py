"""camdi-lab's stable_save, from MDGammage/camdi-lab a2509ab model/gen_model.py, copied verbatim as the reference this pack must
match byte for byte. Do not edit: a change here is a change to what the pack is held to."""
import re
import struct
import sys
import zipfile
import zlib

_MS = re.compile(rb'"ms":-?[0-9][0-9.eE+-]*')


def stable_save(path):
    """Make a saved design the same bytes for the same script (as MCS cad/3d/sclib.py). solidcraft-cli records each
    feature's build time ("ms") in the container's cache/model.json, the one part of a save that changes from run to
    run. Every "ms" is set to 0 and the zip rewritten: the other entries keep the CLI's compressed bytes, and
    cache/model.json is stored uncompressed, so the result does not hang on this machine's zlib. A design with no
    cache/model.json, or none with a timing in it, is left alone."""
    with open(path, "rb") as f:
        data = f.read()
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if "cache/model.json" not in z.namelist():
            return
        model = z.read("cache/model.json")
    fixed = _MS.sub(b'"ms":0', model)
    if fixed == model:
        return
    out, central = bytearray(), bytearray()
    for i in infos:
        name = i.filename.encode("utf-8")
        if i.flag_bits & 0x08 or i.file_size >= 0xFFFFFFFF or i.compress_size >= 0xFFFFFFFF:
            sys.exit("gen_model.stable_save: %s: %s is in a form this rewrite does not copy" % (path, i.filename))
        if i.filename == "cache/model.json":
            body, method, crc, size = fixed, zipfile.ZIP_STORED, zlib.crc32(fixed), len(fixed)
        else:
            n, e = struct.unpack("<HH", data[i.header_offset + 26:i.header_offset + 30])
            start = i.header_offset + 30 + n + e
            body, method, crc, size = data[start:start + i.compress_size], i.compress_type, i.CRC, i.file_size
        dt = i.date_time
        dos_t = (dt[3] << 11) | (dt[4] << 5) | (dt[5] // 2)
        dos_d = ((dt[0] - 1980) << 9) | (dt[1] << 5) | dt[2]
        offset = len(out)
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, method, dos_t, dos_d, crc, len(body), size,
                           len(name), 0) + name + body
        central += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, (i.create_system << 8) | i.create_version,
                               20, 0, method, dos_t, dos_d, crc, len(body), size, len(name), 0, 0, 0,
                               i.internal_attr, i.external_attr, offset) + name
    cd_at = len(out)
    out += central + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(infos), len(infos), len(central), cd_at, 0)
    with open(path, "wb") as f:
        f.write(bytes(out))

