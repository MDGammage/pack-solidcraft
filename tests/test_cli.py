"""cli: the pinned version, CPU meshing, and a save that leaves no backup and keeps the old design when a run fails.
solidcraft-cli is a fake (a script that records its arguments and environment), so the tests need no CAD."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))

from solidcraft_pack import cli, stable  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, zipfile
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "gpu": os.environ.get("SOLIDCRAFT_GPU")}) + "\n")
a = sys.argv[1:]
if a == ["--version"]:
    print("solidcraft-cli " + os.environ.get("FAKE_VERSION", "0.53.0")); sys.exit(0)
if os.environ.get("FAKE_FAIL"):
    print("boom", file=sys.stderr); sys.exit(3)
if a[0] == "run":
    for i, x in enumerate(a):
        if x == "--out":
            open(a[i + 1], "w").write("export\n")
        if x == "--save":
            with zipfile.ZipFile(a[i + 1], "w") as z:
                z.writestr("design.json", "{}")
                z.writestr("cache/model.json", '{"ms":4}')
            open(a[i + 1] + ".bak", "w").write("backup")
if a[0] == "eval":
    print('{"bodies": 1}')
'''


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = os.path.join(self.tmp, "solidcraft-cli")
        with open(self.fake, "w") as f:
            f.write(FAKE)
        os.chmod(self.fake, 0o755)
        self.log = os.path.join(self.tmp, "log")
        self.env = {"SOLIDCRAFT_CLI": self.fake, "FAKE_LOG": self.log}
        self.old = {k: os.environ.get(k) for k in ("SOLIDCRAFT_CLI", "FAKE_LOG", "FAKE_VERSION", "FAKE_FAIL",
                                                     "SOLIDCRAFT_GPU")}
        os.environ.update(self.env)
        os.environ["SOLIDCRAFT_GPU"] = "gpu"
        self.addCleanup(self.restore)
        self.script = os.path.join(self.tmp, "model.json")
        with open(self.script, "w") as f:
            f.write("{}")

    def restore(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def calls(self):
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def test_the_pin_must_match_exactly(self):
        self.assertEqual(cli.check("0.53.0"), self.fake)
        os.environ["FAKE_VERSION"] = "0.53.01"
        with self.assertRaises(cli.CliError):
            cli.check("0.53.0")

    def test_a_missing_cli_is_an_error_naming_the_version(self):
        os.environ["SOLIDCRAFT_CLI"] = os.path.join(self.tmp, "nothing")
        with self.assertRaisesRegex(cli.CliError, "0.53.0 is needed"):
            cli.check("0.53.0")

    def test_find_prefers_the_env_then_the_versioned_name(self):
        self.assertEqual(cli.find("0.53.0"), self.fake)
        del os.environ["SOLIDCRAFT_CLI"]
        versioned = os.path.join(self.tmp, "solidcraft-cli-0.53.0")
        shutil.copy(self.fake, versioned)
        old = os.environ["PATH"]
        os.environ["PATH"] = self.tmp + os.pathsep + old
        try:
            self.assertEqual(cli.find("0.53.0"), versioned)
            self.assertEqual(cli.find("0.54.0"), "solidcraft-cli")
        finally:
            os.environ["PATH"] = old

    def test_build_meshes_on_the_cpu_and_saves_stably_with_no_backup(self):
        out = os.path.join(self.tmp, "model.step")
        design = os.path.join(self.tmp, "model.solidcraft")
        cli.build("0.53.0", self.script, [out], design)
        run = [c for c in self.calls() if c["argv"][0] == "run"][0]
        self.assertEqual(run["gpu"], "cpu")
        self.assertIn("--quiet", run["argv"])
        self.assertTrue(os.path.exists(out))
        with zipfile.ZipFile(design) as z:
            self.assertEqual(z.namelist(), ["design.json"])
        self.assertEqual(sorted(os.listdir(self.tmp)), ["log", "model.json", "model.solidcraft", "model.step",
                                                        "solidcraft-cli"])

    def test_build_can_keep_the_cache_with_zero_timings(self):
        design = os.path.join(self.tmp, "model.solidcraft")
        cli.build("0.53.0", self.script, save=design, mode=stable.ZERO_TIMINGS)
        with zipfile.ZipFile(design) as z:
            self.assertEqual(z.read("cache/model.json"), b'{"ms":0}')

    def test_a_failed_run_keeps_the_old_design(self):
        design = os.path.join(self.tmp, "model.solidcraft")
        with open(design, "w") as f:
            f.write("old")
        os.environ["FAKE_FAIL"] = "1"
        with self.assertRaisesRegex(cli.CliError, "boom"):
            cli.build("0.53.0", self.script, save=design)
        with open(design) as f:
            self.assertEqual(f.read(), "old")
        self.assertFalse([n for n in os.listdir(self.tmp) if n.startswith(".sc-save-")])

    def test_snapshot_takes_a_view_or_a_camera(self):
        png = os.path.join(self.tmp, "a.png")
        cli.snapshot("0.53.0", png, design=self.script, view="top")
        cli.snapshot("0.53.0", png, script=self.script, view='{"yaw": 1}')
        a, b = [c["argv"] for c in self.calls() if c["argv"][0] == "snapshot"]
        self.assertEqual(a[1:3], ["--in", self.script])
        self.assertEqual(a[-2:], ["--view", "top"])
        self.assertEqual(b[1], self.script)
        self.assertEqual(b[-2:], ["--camera", '{"yaw": 1}'])
        with self.assertRaises(ValueError):
            cli.snapshot("0.53.0", png)

    def test_evaluate_returns_the_json(self):
        self.assertEqual(json.loads(cli.evaluate("0.53.0", self.script)), {"bodies": 1})


if __name__ == "__main__":
    unittest.main()
