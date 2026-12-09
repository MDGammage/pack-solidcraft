"""solidcraft-cli, pinned and run the same way on every machine.

The CLI version is the pack's (release.VERSION, also cli.VERSION): a product takes a new CLI by bumping its pack
pin. A version passed in must be that one or a product's own older pin while it moves; None means the pack's. find() takes $SOLIDCRAFT_CLI, else `solidcraft-cli-<version>` on PATH (how hal keeps a pinned
version beside a newer default), else `solidcraft-cli`. Every run sets SOLIDCRAFT_GPU=cpu: with a GPU (hal) the CLI
meshed a body differently from a machine without one (CI's runner), so the same script gave different bytes.
"""
import os
import shutil
import subprocess
import tempfile

from . import release, stable

VERSION = release.VERSION


class CliError(Exception):
    pass


def find(version=None):
    version = version or VERSION
    return os.environ.get("SOLIDCRAFT_CLI") or shutil.which("solidcraft-cli-" + version) or "solidcraft-cli"


def _env():
    return dict(os.environ, SOLIDCRAFT_GPU="cpu")


def check(version=None, cli=None):
    """The CLI's path, once its --version names exactly the pinned version; CliError otherwise."""
    version = version or VERSION
    cli = cli or find(version)
    try:
        out = subprocess.run([cli, "--version"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        raise CliError("solidcraft-cli %s is needed (set SOLIDCRAFT_CLI): %s" % (version, e))
    if version not in out.split():
        raise CliError("solidcraft-cli %s is needed, found %r: the model is pinned so its exports are byte-stable"
                       % (version, out.strip()))
    return cli


def _run(cmd, cwd, what):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=_env())
    if r.returncode != 0:
        raise CliError("solidcraft-cli %s failed:\n%s%s" % (what, r.stdout[-3000:], r.stderr[-3000:]))
    return r


def build(version, script, outs=(), save=None, mode=stable.DROP_CACHE, cwd=None, extra=()):
    """Run the script: each export in outs (format from its extension) and, with save, the native design.

    solidcraft-cli keeps <design>.bak when --save overwrites a design, and names the design after its file. So the
    design is saved under its own name in a fresh folder beside the target, made stable (stable.stable_save, mode),
    and moved into place: no backup is left, and a failed run keeps the old design."""
    cli = check(version)
    cmd = [cli, "run", os.path.abspath(script), "--quiet"]
    for o in outs:
        cmd += ["--out", os.path.abspath(o)]
    cmd += list(extra)
    tmp = None
    if save:
        save = os.path.abspath(save)
        tmp = tempfile.mkdtemp(prefix=".sc-save-", dir=os.path.dirname(save))
        cmd += ["--save", os.path.join(tmp, os.path.basename(save))]
    try:
        _run(cmd, cwd, "run")
        if save:
            saved = os.path.join(tmp, os.path.basename(save))
            stable.stable_save(saved, mode)
            os.replace(saved, save)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def snapshot(version, out, script=None, design=None, view="iso", width=1600, height=1000, extra=(), cwd=None):
    """A PNG of a script or a saved design; a view name, or a camera as JSON ('{...}')."""
    if (script is None) == (design is None):
        raise ValueError("give a script or a design")
    cmd = [check(version), "snapshot"]
    cmd += [os.path.abspath(script)] if script else ["--in", os.path.abspath(design)]
    cmd += ["--out", os.path.abspath(out), "--width", str(width), "--height", str(height)]
    cmd += ["--camera", view] if view.startswith("{") else ["--view", view]
    _run(cmd + list(extra), cwd, "snapshot")


def evaluate(version, path, cwd=None):
    """solidcraft-cli eval's JSON text for a script or a design."""
    return _run([check(version), "eval", os.path.abspath(path)], cwd, "eval").stdout
