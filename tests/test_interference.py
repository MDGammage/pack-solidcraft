"""interference.problems and report: a count of 0 alone never passes."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from solidcraft_pack import interference  # noqa: E402

CLEAN = {"count": 0, "checked": 12, "unchecked": []}


class Problems(unittest.TestCase):
    def test_a_clean_result_passes(self):
        self.assertEqual(interference.problems(CLEAN), [])

    def test_an_overlap_fails_with_its_pair_and_volume(self):
        got = interference.problems(dict(CLEAN, count=1, interferences=[{"a": "lid", "b": "post", "volume_mm3": 12.345}]))
        self.assertEqual(got, ["1 overlaps:", "  lid / post: 12.3 mm3"])

    def test_a_pair_not_checked_fails_though_the_count_is_0(self):
        got = interference.problems(dict(CLEAN, unchecked=[{"a": "x", "b": "y", "reason": "boolean failed"}]))
        self.assertEqual(got, ["1 pairs not checked:", "  x / y: boolean failed"])

    def test_every_sign_of_an_incomplete_check_fails(self):
        for k in interference.INCOMPLETE:
            self.assertEqual(interference.problems(dict(CLEAN, **{k: 3})), ["%s: 3" % k], k)

    def test_a_result_that_is_not_an_interference_check_fails(self):
        for bad in (None, {}, {"count": 0, "checked": 1}, ["count"]):
            self.assertTrue(interference.problems(bad)[0].startswith("not an interference result"), bad)


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_on(self, results):
        path = os.path.join(self.tmp, "results.json")
        with open(path, "w") as f:
            json.dump(results, f)
        return subprocess.run([os.path.join(ROOT, "bin", "sc-check-interference"), path, "the box"],
                              capture_output=True, text=True)

    def test_clean_exits_0_with_its_summary(self):
        r = self.run_on({"results": [{"op": "box"}, CLEAN]})
        self.assertEqual((r.returncode, r.stdout), (0, "interference (the box): 0 overlaps over 12 bodies, "
                                                        "0 pairs not checked\n"))

    def test_the_last_result_is_the_one_judged(self):
        self.assertEqual(self.run_on([CLEAN, {"op": "export"}]).returncode, 1)

    def test_no_results_fails(self):
        r = self.run_on({"results": []})
        self.assertEqual((r.returncode, r.stdout.splitlines()[0]), (1, "interference (the box): no result"))

    def test_wrong_arguments_print_the_usage(self):
        r = subprocess.run([os.path.join(ROOT, "bin", "sc-check-interference")], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sc-check-interference <results.json>", r.stderr)


if __name__ == "__main__":
    unittest.main()
