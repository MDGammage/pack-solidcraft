"""release: the pinned version and digest, and install() from a made-up release tarball (no network)."""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from solidcraft_pack import cli, release  # noqa: E402

V = "9.9.9"


def tarball(path, top=None, members=None):
    """A release-shaped tarball: <top>/bin/solidcraft-cli plus any extra members [(name, bytes)]."""
    top = top or release.name(V)
    with tarfile.open(path, "w:gz") as t:
        for n, body in [(top + "/bin/solidcraft-cli", b"#!/bin/sh\necho solidcraft-cli " + V.encode() + b"\n")] \
                + (members or []):
            info = tarfile.TarInfo(n)
            info.size, info.mode = len(body), 0o755
            t.addfile(info, io.BytesIO(body))
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class Pin(unittest.TestCase):
    def test_one_version_with_a_digest(self):
        self.assertRegex(release.VERSION, r"^\d+\.\d+\.\d+$")
        self.assertRegex(release.SHA256[release.PLATFORM], r"^[0-9a-f]{64}$")
        self.assertEqual(cli.VERSION, release.VERSION)
        self.assertEqual(release.url(), "https://github.com/tangency-labs/solidcraft/releases/download/v%s/"
                         "solidcraft-%s-linux-x86_64.tar.gz" % (release.VERSION, release.VERSION))

    def test_the_cli_defaults_to_the_packs_version(self):
        old = os.environ.pop("SOLIDCRAFT_CLI", None)
        self.addCleanup(lambda: old is not None and os.environ.__setitem__("SOLIDCRAFT_CLI", old))
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "solidcraft-cli")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\necho solidcraft-cli %s\n" % release.VERSION)
            os.chmod(fake, 0o755)
            self.assertEqual(cli.check(cli=fake), fake)
            with self.assertRaises(cli.CliError):
                cli.check("0.0.1", cli=fake)


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.src = os.path.join(self.tmp, "r.tar.gz")
        self.dest = os.path.join(self.tmp, "dest")

    def test_installs_once_and_runs(self):
        sha = tarball(self.src)
        path = release.install(self.dest, version=V, sha256=sha, source=self.src)
        self.assertEqual(path, release.cli_path(self.dest, V))
        self.assertEqual(subprocess.run([path], capture_output=True, text=True).stdout.strip(), "solidcraft-cli " + V)
        os.remove(self.src)                                 # kept: a second install needs no source
        self.assertEqual(release.install(self.dest, version=V, sha256=sha, source=self.src), path)
        self.assertEqual(sorted(os.listdir(self.dest)), [release.name(V)])

    def test_a_wrong_digest_installs_nothing(self):
        tarball(self.src)
        with self.assertRaises(release.ReleaseError) as e:
            release.install(self.dest, version=V, sha256="0" * 64, source=self.src)
        self.assertIn("digest", str(e.exception))
        self.assertEqual(os.listdir(self.dest), [])

    def test_another_version_needs_its_digest(self):
        tarball(self.src)
        with self.assertRaises(release.ReleaseError) as e:
            release.install(self.dest, version=V, source=self.src)
        self.assertIn("no digest", str(e.exception))

    def test_a_member_outside_the_release_folder_is_refused(self):
        for bad in ("../evil", "other/x", "/abs"):
            sha = tarball(self.src, members=[(bad if bad.startswith(("/", "..", "other")) else bad, b"x")])
            with self.assertRaises(release.ReleaseError, msg=bad):
                release.install(self.dest, version=V, sha256=sha, source=self.src)
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil")))

    def test_a_release_with_no_cli_is_refused(self):
        sha = tarball(self.src, top="x")
        with self.assertRaises(release.ReleaseError):
            release.install(self.dest, version=V, sha256=sha, source=self.src)

    def test_a_missing_source_says_so(self):
        with self.assertRaises(release.ReleaseError):
            release.install(self.dest, version=V, sha256="0" * 64, source=os.path.join(self.tmp, "nope"))


class Command(unittest.TestCase):
    BIN = os.path.join(ROOT, "bin", "sc-install")

    def run_(self, *args, env=None):
        return subprocess.run([sys.executable, self.BIN, *args], capture_output=True, text=True,
                              env=dict(os.environ, **(env or {})))

    def test_version(self):
        self.assertEqual(self.run_("--version").stdout.strip(), release.VERSION)

    def test_github_env(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "r.tar.gz")
            # the pinned version, with a made-up tarball: the command checks the pinned digest, so this one fails
            tarball(src, top=release.name())
            env = {"GITHUB_ENV": os.path.join(d, "env"), "GITHUB_PATH": os.path.join(d, "path")}
            r = self.run_("--dest", os.path.join(d, "dest"), "--source", src, "--github-env", env=env)
            self.assertEqual(r.returncode, 1)
            self.assertIn("not the pinned", r.stderr)
            self.assertFalse(os.path.exists(env["GITHUB_ENV"]))
            # an install already there is used as it is, and the job's environment is written
            cli_ = release.cli_path(os.path.join(d, "dest"))
            os.makedirs(os.path.dirname(cli_))
            with open(cli_, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(cli_, 0o755)
            r = self.run_("--dest", os.path.join(d, "dest"), "--github-env", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), cli_)
            with open(env["GITHUB_ENV"]) as f:
                self.assertEqual(f.read(), "SOLIDCRAFT_CLI=%s\nSOLIDCRAFT_VERSION=%s\n" % (cli_, release.VERSION))
            with open(env["GITHUB_PATH"]) as f:
                self.assertEqual(f.read(), os.path.dirname(cli_) + "\n")
            r = self.run_("--dest", os.path.join(d, "dest"), "--github-env",
                          env={"GITHUB_ENV": "", "GITHUB_PATH": ""})
            self.assertEqual(r.returncode, 2)


@unittest.skipUnless(os.environ.get("SC_INSTALL_NETWORK"), "set SC_INSTALL_NETWORK=1 to download the real release")
class RealRelease(unittest.TestCase):
    def test_the_pinned_release_installs_and_reports_its_version(self):
        with tempfile.TemporaryDirectory() as d:
            path = release.install(d)
            out = subprocess.run([path, "--version"], capture_output=True, text=True).stdout.split()
            self.assertIn(release.VERSION, out)


if __name__ == "__main__":
    unittest.main()
