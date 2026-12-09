"""MCS's stable_save, from MDGammage/mcs-v2 c595798 cad/3d/sclib.py, copied verbatim as the reference this pack must
match byte for byte. Do not edit: a change here is a change to what the pack is held to."""
import re
import struct
import sys
import zipfile
import zlib

CACHE = ("cache/model.json", "cache/bodies.bin")


def stable_save(path):
    """Leave the cached model out of a saved design (the CACHE entries), so git holds the design's
    history and not its evaluated bodies: 0.53.0's cache makes the nine designs 28 MB. It also makes
    the save the same bytes for the same script: the cache records each feature's build time, and
    whether it is written at all depends on whether a background check has finished. A design
    opened without it rebuilds its model from its timeline. The other entries keep the CLI's
    compressed bytes as they are. A design with no cached model is left alone."""
    with open(path, "rb") as f:
        data = f.read()
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
    keep = [i for i in infos if i.filename not in CACHE]
    if len(keep) == len(infos):
        return
    out, central = bytearray(), bytearray()
    for i in keep:
        name = i.filename.encode("utf-8")
        if i.flag_bits & 0x08 or i.file_size >= 0xFFFFFFFF or i.compress_size >= 0xFFFFFFFF:
            sys.exit("sclib.stable_save: %s: %s is in a form this rewrite does not copy" % (path, i.filename))
        n, e = struct.unpack("<HH", data[i.header_offset + 26:i.header_offset + 30])
        start = i.header_offset + 30 + n + e
        body = data[start:start + i.compress_size]
        dt = i.date_time
        dos_t = (dt[3] << 11) | (dt[4] << 5) | (dt[5] // 2)
        dos_d = ((dt[0] - 1980) << 9) | (dt[1] << 5) | dt[2]
        offset = len(out)
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, i.compress_type, dos_t, dos_d, i.CRC, len(body),
                           i.file_size, len(name), 0) + name + body
        central += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, (i.create_system << 8) | i.create_version,
                               20, 0, i.compress_type, dos_t, dos_d, i.CRC, len(body), i.file_size, len(name),
                               0, 0, 0, i.internal_attr, i.external_attr, offset) + name
    cd_at = len(out)
    out += central + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(keep), len(keep), len(central), cd_at, 0)
    with open(path, "wb") as f:
        f.write(bytes(out))

