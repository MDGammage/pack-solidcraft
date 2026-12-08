"""stable.stable_save matches, byte for byte, the two copies it replaces (tests/reference/), on saves shaped as
solidcraft-cli writes them, and makes two saves of one script the same bytes."""
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))

from solidcraft_pack import stable  # noqa: E402
from tests.reference import lab_gen_model, mcs_sclib  # noqa: E402


def save(path, ms=(12.5, 3), cache=True, bodies=True, when=(2026, 12, 8, 17, 30, 4)):
    """A design as solidcraft-cli saves one: deflated history and settings, and the cache (timings in it)."""
    with zipfile.ZipFile(path, "w") as z:
        for name, text in (("design.json", '{"timeline": [' + ", ".join('{"op": "box%d"}' % i for i in range(40)) + "]}"),
                           ("settings.json", '{"units": "mm"}')):
            z.writestr(zipfile.ZipInfo(name, when), text, compress_type=zipfile.ZIP_DEFLATED)
        if cache:
            model = '{"features": [%s]}' % ", ".join('{"id": %d, "ms":%s}' % (i, m) for i, m in enumerate(ms))
            z.writestr(zipfile.ZipInfo("cache/model.json", when), model, compress_type=zipfile.ZIP_DEFLATED)
        if bodies:
            z.writestr(zipfile.ZipInfo("cache/bodies.bin", when), bytes(range(256)) * 20,
                       compress_type=zipfile.ZIP_DEFLATED)


def read(path):
    with open(path, "rb") as f:
        return f.read()


class Stable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def pair(self, name, **kw):
        a, b = os.path.join(self.tmp, name + "-a.solidcraft"), os.path.join(self.tmp, name + "-b.solidcraft")
        save(a, **kw)
        shutil.copy(a, b)
        return a, b

    def test_drop_cache_is_mcss_byte_for_byte(self):
        for kw in ({}, {"bodies": False}, {"cache": False, "bodies": False}):
            a, b = self.pair("drop", **kw)
            stable.stable_save(a, stable.DROP_CACHE)
            mcs_sclib.stable_save(b)
            self.assertEqual(read(a), read(b), kw)

    def test_zero_timings_is_the_labs_byte_for_byte(self):
        for kw in ({}, {"ms": (0, 0)}, {"cache": False}, {"ms": (-1.5e3, 7)}):
            a, b = self.pair("zero", **kw)
            stable.stable_save(a, stable.ZERO_TIMINGS)
            lab_gen_model.stable_save(b)
            self.assertEqual(read(a), read(b), kw)

    def test_two_saves_of_one_script_become_the_same_bytes(self):
        for mode in (stable.DROP_CACHE, stable.ZERO_TIMINGS):
            a, b = os.path.join(self.tmp, "1.solidcraft"), os.path.join(self.tmp, "2.solidcraft")
            save(a, ms=(12.5, 3))
            save(b, ms=(99, 0.25))
            self.assertNotEqual(read(a), read(b))
            stable.stable_save(a, mode)
            stable.stable_save(b, mode)
            self.assertEqual(read(a), read(b), mode)

    def test_drop_cache_leaves_the_history_readable(self):
        a, _ = self.pair("h")
        self.assertTrue(stable.stable_save(a))
        with zipfile.ZipFile(a) as z:
            self.assertEqual(z.namelist(), ["design.json", "settings.json"])
            self.assertIsNone(z.testzip())
            self.assertIn('"op": "box39"', z.read("design.json").decode())

    def test_zero_timings_keeps_the_cache_stored_and_readable(self):
        a, _ = self.pair("z")
        self.assertTrue(stable.stable_save(a, stable.ZERO_TIMINGS))
        with zipfile.ZipFile(a) as z:
            self.assertIsNone(z.testzip())
            info = z.getinfo("cache/model.json")
            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
            self.assertNotIn(b'"ms":12.5', z.read("cache/model.json"))

    def test_nothing_to_change_leaves_the_file_alone(self):
        a, b = self.pair("n", cache=False, bodies=False)
        self.assertFalse(stable.stable_save(a, stable.DROP_CACHE))
        self.assertFalse(stable.stable_save(a, stable.ZERO_TIMINGS))
        self.assertEqual(read(a), read(b))

    def test_an_unknown_mode_is_refused(self):
        a, _ = self.pair("m")
        with self.assertRaises(ValueError):
            stable.stable_save(a, "zero")


if __name__ == "__main__":
    unittest.main()
