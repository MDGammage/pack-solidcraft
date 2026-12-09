"""The solidcraft-cli release this pack pins, and how to install it.

A product's committed models are the bytes one CLI version writes. The version lives here, once, with the release's
digest, so a product takes a new CLI by bumping its pack pin: its CI installs what the pack names, and a rebuild in
that same PR shows whether its models changed.

- VERSION: the pinned solidcraft-cli. SHA256: the release tarball's digest, per platform.
- install(dest): download the release into dest (once), check the digest, unpack, and return the CLI's path.
  `bin/sc-install` does the same from a shell and, in a GitHub job, sets SOLIDCRAFT_CLI and SOLIDCRAFT_VERSION.

Releases come from tangency-labs/solidcraft on GitHub. The browser-download URL has failed (504) while the REST
API served the same asset (MCS, 2026-11-08), so with a token install() falls back to the API. The digest is checked
either way.
"""
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import urllib.request

VERSION = "0.53.0"
SHA256 = {"linux-x86_64": "796a5783e4b9875175e9ae690b2ea4605a04f9cfb260b5f3b0ec34aa82fc73d5"}
REPO = "tangency-labs/solidcraft"
PLATFORM = "linux-x86_64"


class ReleaseError(Exception):
    pass


def name(version=VERSION, platform=PLATFORM):
    return "solidcraft-%s-%s" % (version, platform)


def cli_path(dest, version=VERSION, platform=PLATFORM):
    return os.path.join(dest, name(version, platform), "bin", "solidcraft-cli")


def url(version=VERSION, platform=PLATFORM):
    return "https://github.com/%s/releases/download/v%s/%s.tar.gz" % (REPO, version, name(version, platform))


def _get(src, path, headers=None):
    req = urllib.request.Request(src, headers=headers or {})
    with urllib.request.urlopen(req, timeout=300) as r, open(path, "wb") as f:
        shutil.copyfileobj(r, f)


def _from_api(version, platform, path, token):
    auth = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"}
    req = urllib.request.Request("https://api.github.com/repos/%s/releases/tags/v%s" % (REPO, version), headers=auth)
    with urllib.request.urlopen(req, timeout=60) as r:
        assets = json.load(r)["assets"]
    want = name(version, platform) + ".tar.gz"
    asset = next((a for a in assets if a["name"] == want), None)
    if asset is None:
        raise ReleaseError("release v%s has no %s" % (version, want))
    _get(asset["url"], path, dict(auth, Accept="application/octet-stream"))


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def install(dest, version=VERSION, platform=PLATFORM, sha256=None, source=None, token=None):
    """Install the release into dest and return the CLI's path. An install already there is kept.

    source overrides where the tarball comes from (a URL or a local path, for tests and offline machines); the
    digest is checked whatever the source."""
    want = (sha256 or SHA256.get(platform)) if version == VERSION else sha256
    if not want:
        raise ReleaseError("no digest for solidcraft-cli %s on %s: give one" % (version, platform))
    cli = cli_path(dest, version, platform)
    if os.path.isfile(cli) and os.access(cli, os.X_OK):
        return cli
    os.makedirs(dest, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".sc-install-", dir=dest)
    try:
        tarball = os.path.join(tmp, name(version, platform) + ".tar.gz")
        src = source or url(version, platform)
        try:
            if os.path.exists(src):
                shutil.copyfile(src, tarball)
            else:
                _get(src, tarball)
        except (OSError, ValueError) as e:
            if source or not token:
                raise ReleaseError("cannot download %s: %s" % (src, e))
            _from_api(version, platform, tarball, token)
        got = digest(tarball)
        if got != want:
            raise ReleaseError("%s has digest %s, not the pinned %s" % (os.path.basename(tarball), got, want))
        with tarfile.open(tarball) as t:
            top = name(version, platform)
            for m in t.getmembers():
                parts = m.name.split("/")
                if parts[0] != top or ".." in parts or m.name.startswith("/") or m.issym() and os.path.isabs(m.linkname):
                    raise ReleaseError("%s holds %r, outside %s/" % (os.path.basename(tarball), m.name, top))
            t.extractall(tmp)
        if not os.path.isfile(os.path.join(tmp, top, "bin", "solidcraft-cli")):
            raise ReleaseError("%s has no bin/solidcraft-cli" % os.path.basename(tarball))
        os.replace(os.path.join(tmp, top), os.path.join(dest, top))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return cli
