# -*- coding: utf-8 -*-
"""A clearance sweep: drive a model's joints through a grid of poses and ask solidcraft-cli, at each pose, how close
the moving bodies come to everything else (pack-solidcraft's sweep engine; MCS's check_clearance.py is its first user).

The engine knows nothing about one machine. A product says which joints move, over which poses, and which calls to
make at each pose (an `inspect.clearance` call is a list of `bodies` against a list of `against`, plus its params);
the engine writes the script, runs it in chunks through parallel solidcraft-cli processes, keeps a result cache keyed
by the hash of every body a call names (so a rerun asks only about what changed), and compares two reports.

    steps, grid values           steps(lo, hi, step)
    reach pruning                gap, sweep_box, reach, beyond
    the script and the run       drive_script, run, MemoryShort, deal, run_pool
    the result cache             tidy, Cache, record, changed, plan_call, merge_call, settle, sweep
    brackets                     bracket_fresh, bracket_key
    two reports of one model     untimed, differences, compare
    tiers                        TIERS, stamp, read_stamp

Tiers (fail fast, as gauge screens before it converges): `quick` is home, the travel limits and a few named extremes,
for every pull request; `cached` is the full grid with the cache; `full` is the full grid with no cache, which a
release needs for the model it releases. A report says its tier and the model's hash on one line (stamp()).

A joint is any object with .name, .type ("slider" or "revolute"), .axis, .point, .limits, .parent and .child, as
SolidCraft's assembly joints are. A pose is any object; the product gives the engine its key (Cache) and its values
(drive_script).
"""
import collections
import difflib
import gzip
import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

FULL = "full"                         # a call issued whole, as a sweep issued every call before the cache
PAIR_LISTS = ("overlaps", "near", "unchecked")
CACHE_FORMAT = 1
CHUNK_POSES = 33
TIERS = ("quick", "cached", "full")


# ---------------------------------------------------------------------------------------------
# Pose grids
# ---------------------------------------------------------------------------------------------
def steps(lo, hi, step):
    """lo to hi in step, both ends and 0 (when inside) included."""
    out, k = [], 0
    while lo + k * step < hi - 1e-9:
        out.append(round(lo + k * step, 6))
        k += 1
    out.append(float(hi))
    if lo <= 0.0 <= hi:
        out.append(0.0)
    return sorted(set(out))


# ---------------------------------------------------------------------------------------------
# Reach: the bodies no moving body can come near, from the joint limits alone
# ---------------------------------------------------------------------------------------------
def gap(a, b):
    """Least distance between two boxes [[x, y, z] min, [x, y, z] max], mm (0 where they touch)."""
    g = [max(b[0][i] - a[1][i], a[0][i] - b[1][i], 0.0) for i in range(3)]
    return math.sqrt(sum(x * x for x in g))


def sweep_box(box, j, who="sweep"):
    """A box enclosing `box` moved through joint j's whole range, j at home: a slider's box swept
    along its axis over its limits (and 0, the home value); a revolute's box turned a full turn about
    its axis, whatever its limits, so the bound holds for any tilt or rotation. A box turned about an
    axis stays inside the box round its corners' circles (the turned box is the hull of its turned
    corners), and a circle of radius r about unit axis e spans r sqrt(1 - e_i^2) each way in i."""
    e = [float(c) for c in j.axis]
    n = math.sqrt(sum(c * c for c in e))
    e = [c / n for c in e]
    lo, hi = [list(box[0]), list(box[1])]
    if j.type == "slider":
        t0, t1 = min(0.0, *map(float, j.limits)), max(0.0, *map(float, j.limits))
        return [[lo[i] + min(t0 * e[i], t1 * e[i]) for i in range(3)],
                [hi[i] + max(t0 * e[i], t1 * e[i]) for i in range(3)]]
    if j.type != "revolute":
        raise SystemExit("%s: joint %s has type %r, which sweep_box() cannot bound" % (who, j.name, j.type))
    p = [float(c) for c in j.point]
    out = [[math.inf] * 3, [-math.inf] * 3]
    for corner in itertools.product(*zip(lo, hi)):
        d = [corner[i] - p[i] for i in range(3)]
        h = sum(d[i] * e[i] for i in range(3))
        c = [p[i] + h * e[i] for i in range(3)]
        r = math.sqrt(max(0.0, sum((d[i] - h * e[i]) ** 2 for i in range(3))))
        for i in range(3):
            s_i = r * math.sqrt(max(0.0, 1.0 - e[i] * e[i]))
            out[0][i] = min(out[0][i], c[i] - s_i)
            out[1][i] = max(out[1][i], c[i] + s_i)
    return out


def reach(chain, boxes, comp, joints, who="sweep"):
    """Per moving component, a box holding its bodies at every pose the joints allow: their home box
    swept by the joint carrying the component, then by each joint above it out to the base (the
    chain's motions compose leaf first, each about its axis at home). The base's box is its home box.
    `comp` maps each chain body to its component."""
    up = {j.child: j for j in joints}
    homes = collections.OrderedDict()
    for b in chain:
        if b in boxes:
            c = comp[b]
            h = homes.get(c)
            homes[c] = [list(boxes[b][0]), list(boxes[b][1])] if h is None else \
                [[min(h[0][i], boxes[b][0][i]) for i in range(3)], [max(h[1][i], boxes[b][1][i]) for i in range(3)]]
    out = collections.OrderedDict()
    for c, box in homes.items():
        k = c
        while k in up:
            box = sweep_box(box, up[k], who)
            k = up[k].parent
        out[c] = box
    return out


def beyond(others, reach_boxes, boxes, near_mm):
    """(kept, left out): the bodies of `others` within near_mm of some reach box, and the rest. A body
    with no box is kept; with no reach box every body is kept."""
    if not reach_boxes:
        return list(others), []
    kept = [b for b in others if b not in boxes or min(gap(boxes[b], r) for r in reach_boxes) <= near_mm]
    return kept, [b for b in others if b not in kept]


# ---------------------------------------------------------------------------------------------
# The script and the run
# ---------------------------------------------------------------------------------------------
def drive_script(poses, work, axes, joint_name):
    """For each pose of `work` ([(pose index, [(call, part, command)])], in order): joint.drive
    for each joint whose value changes (all at the first), then its clearance calls. `axes` names
    the pose's values in drive order, `joint_name(axis)` the joint for each. Returns the commands
    and, per command, what it is for: ("drive", pose, axis, value) or (call, pose, part, None), part
    None for a call issued whole."""
    cmds, plan, now = [], [], {}
    for i, calls in work:
        p = poses[i]
        for k in axes:
            val = getattr(p, k)
            if now.get(k) != val:
                cmds.append({"command": "joint.drive",
                             "params": {"joint": joint_name(k), "value": val, "quiet": True}})
                plan.append(("drive", i, k, val))
                now[k] = val
        for kind, part, cmd in calls:
            cmds.append(cmd)
            plan.append((kind, i, part, None))
    return cmds, plan


MEMORY_SHORT = "not enough available memory"


class MemoryShort(Exception):
    """solidcraft-cli refused a step because the machine was short of memory at that moment
    (0.53.0: "not enough available memory (239 MiB available, need at least 256 MiB)"). The same
    chunk can run again once fewer processes share the machine: run_pool() does that."""


def run(cli, commands, cwd, prefix="sweep-"):
    """Run the script once through solidcraft-cli `cli` in `cwd`; its results and timings, and the wall time."""
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp:
        script, out = os.path.join(tmp, "sweep.json"), os.path.join(tmp, "results.json")
        with open(script, "w", encoding="utf-8") as f:
            json.dump({"commands": commands}, f)
        t0 = time.time()
        r = subprocess.run([cli, "run", script, "--quiet", "--results", "--timings",
                            "--json-out", out], capture_output=True, text=True, cwd=cwd)
        wall = time.time() - t0
        if r.returncode != 0:
            text = "solidcraft-cli run failed:\n%s%s" % (r.stdout[-3000:], r.stderr[-3000:])
            if MEMORY_SHORT in r.stdout or MEMORY_SHORT in r.stderr:
                raise MemoryShort(text)
            sys.exit(text)
        with open(out, encoding="utf-8") as f:
            data = json.load(f)
    if len(data.get("results", [])) != len(commands):
        sys.exit("solidcraft-cli returned %d results for %d commands"
                 % (len(data.get("results", [])), len(commands)))
    return data, wall


def deal(work, jobs, chunk_poses):
    """`work` dealt round-robin into chunks (chunk c takes items c, c + n, ...): at least `jobs`
    of them, and none of more than `chunk_poses` items. Round-robin spreads costly grids across the chunks."""
    n = max(min(jobs, len(work)), -(-len(work) // max(1, chunk_poses)))
    return [work[c::n] for c in range(n)]


def run_pool(machine, chunks, jobs, run_one):
    """Each chunk's commands after the machine build, each its own solidcraft-cli process, at most
    `jobs` side by side. Yields (chunk index, (data, wall)) as each chunk returns. `run_one(commands)`
    runs one process.

    A chunk is submitted only when a worker is free, and its future is let go once its result is
    yielded, so the pool holds at most `jobs` scripts and no result the caller has had. Submitting
    every chunk at once kept every finished future, and with it every chunk's raw result, until the
    last chunk returned: MCS's 3147-pose full sweep grew its parent past 6 GB and ran its container
    out of memory twice (runs 48475931299 and 48564570443, 2026-12-10).

    A chunk that raises MemoryShort goes back to the front of the queue and the pool runs one
    worker fewer from then on; it ends the sweep only when it is short of memory with one worker
    left. Before this, one process finding 239 MiB free against the 256 it needs threw away a
    15-hour release sweep at 97 % (MCS run 48792712258, 2026-12-12, and twice before it)."""
    n = max(1, min(jobs, len(chunks)))
    ex = ThreadPoolExecutor(max_workers=n)
    todo, live, again = iter(enumerate(chunks)), {}, []

    def submit():
        while len(live) < n:
            if again:
                k = again.pop(0)
            else:
                k = next(todo, (None, None))[0]
                if k is None:
                    return
            live[ex.submit(run_one, machine + chunks[k])] = k

    try:
        submit()
        while live:
            done, _ = wait(live, return_when=FIRST_COMPLETED)
            for f in done:
                k = live.pop(f)
                try:
                    got = f.result()
                except MemoryShort as e:
                    if n == 1:
                        sys.exit("%s\nchunk %d was short of memory with one worker left" % (e, k))
                    n -= 1
                    print("chunk %d was short of memory: running it again, %d workers from now on" % (k, n),
                          file=sys.stderr, flush=True)
                    again.append(k)
                    continue
                finally:
                    del f
                yield k, got
                del got
            done = None
            submit()
    finally:
        ex.shutdown(wait=True, cancel_futures=True)


# ---------------------------------------------------------------------------------------------
# The result cache
# ---------------------------------------------------------------------------------------------
# inspect.clearance's entry for a pair of bodies at a pose depends on those two bodies and the pose
# alone: the same entries come back whatever else the call lists and in whatever order (measured
# 2026-11-11 on solidcraft-cli 0.15.0 for MCS's calls). So a pose's result is kept per call with the
# hash of every body it listed, and a later sweep asks SolidCraft only for the pairs with a body
# whose hash differs. Only two things in a result depend on the whole call: the order of its lists
# (`near` comes back by distance, ties in SolidCraft's own body order) and each body's `nearest`.
# tidy() puts every result, cached or not, in one order of its own, and merge_call() rebuilds
# `nearest`, sending a body back for a whole check where the choice is not certain.
def tidy(r):
    """The parts of an inspect.clearance result a sweep reads, in an order that does not depend
    on the call that gave them: overlaps and unchecked pairs by name, near pairs by distance then
    name, nearest by body. A sweep with no cache files its results through this too, so a cached
    sweep and an uncached one file the same entries in the same order."""
    names = lambda e: (e.get("a") or "", e.get("b") or "")                    # noqa: E731
    return {"overlaps": sorted(r.get("overlaps") or [], key=names),
            "near": sorted(r.get("near") or [], key=lambda e: (e["distance_mm"],) + names(e)),
            "unchecked": sorted(r.get("unchecked") or [], key=names),
            "nearest": {b: list(lst[:1]) for b, lst in sorted((r.get("nearest") or {}).items())},
            "truncated": bool(r.get("truncated"))}


class Cache:
    """Under <root>/v<format>-<solidcraft-cli version>/, per pose, gzip JSON: one file for the
    sweep's calls (per call, its params, the hash of every body on each side, and its tidy result)
    and one, `.bracket`, for the bracket checks made about that pose. `key(pose)` is the pose's
    values as a JSON list; it names the file and is checked on reading."""

    def __init__(self, root, cli_version, key, fmt=CACHE_FORMAT):
        self.dir = os.path.join(os.path.expanduser(root), "v%d-%s" % (fmt, cli_version))
        self.key = key

    def path(self, p, kind=""):
        key = json.dumps(self.key(p))
        return os.path.join(self.dir, hashlib.sha256(key.encode()).hexdigest()[:20] + kind + ".json.gz")

    def _load(self, p, kind, field):
        try:
            with gzip.open(self.path(p, kind), "rt", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError, EOFError):
            return {}
        if doc.get("pose") != self.key(p):
            return {}
        return doc.get(field, {})

    def _save(self, p, kind, field, value):
        os.makedirs(self.dir, exist_ok=True)
        tmp = "%s.%d.tmp" % (self.path(p, kind), os.getpid())
        with gzip.GzipFile(tmp, "wb", mtime=0) as f:
            f.write(json.dumps({"pose": self.key(p), field: value},
                               sort_keys=True, ensure_ascii=False).encode("utf-8"))
        os.replace(tmp, self.path(p, kind))

    def load(self, p):
        """{call: record} for pose p; {} when there is none or it cannot be read."""
        return self._load(p, "", "calls")

    def save(self, p, calls):
        self._save(p, "", "calls", calls)

    def load_bracket(self, p):
        """{bracket_key: bracket_record} for the checks about pose p; {} when there is none."""
        return self._load(p, ".bracket", "checks")

    def save_bracket(self, p, checks):
        self._save(p, ".bracket", "checks", checks)


def record(params, bodies, against, hashes, result):
    return {"params": params, "bodies": {b: hashes[b] for b in bodies},
            "against": {b: hashes[b] for b in against}, "result": result}


def changed(params, bodies, against, hashes, rec):
    """The bodies of a call whose cached entries cannot be reused: a hash that differs, a body the
    record lacks on that side, a body that has left. None when the record cannot be used at all."""
    if not rec or rec.get("params") != params:
        return None
    if any(not e.get("a") or not e.get("b") for e in rec["result"]["unchecked"]):
        return None                                  # an entry that names no pair cannot be placed
    out = set()
    for side, now in (("bodies", bodies), ("against", against)):
        was = rec[side]
        out.update(b for b in now if was.get(b) != hashes[b])
        out.update(set(was) - set(now))
    return out


def plan_call(params, bodies, against, hashes, rec, force=()):
    """What to ask SolidCraft for one call at one pose. Returns (C, F, parts): C the changed
    bodies, F the bodies of `bodies` checked again against all of `against`, and parts
    [(part, bodies, against)]:
      FULL  the whole call (no usable record, or `force` is FULL);
      "p1"  F against everything: the changed bodies of `bodies`, those in `force`, and for a call
            with `nearest` in its params any body whose cached nearest other changed or left;
      "p2"  the rest of `bodies` against the changed bodies of `against`.
    No part when nothing changed."""
    C = None if force == FULL else changed(params, bodies, against, hashes, rec)
    if C is None:
        return None, None, [(FULL, bodies, against)]
    F = {b for b in bodies if b in C or b in force}
    if "nearest" in params:
        near = rec["result"]["nearest"]
        F.update(b for b in bodies if not near.get(b) or near[b][0]["body"] in C)
    first = [b for b in bodies if b in F]
    rest = [b for b in bodies if b not in F]
    hot = [b for b in against if b in C]
    parts = [("p1", first, against)] if first else []
    if rest and hot:
        parts.append(("p2", rest, hot))
    return C, F, parts


def merge_call(params, bodies, rec, C, F, fresh):
    """One call's result from its record and the parts run ({part: tidy result}). Returns
    (result, None), or (None, what to run again): FULL when a part came back truncated, or the
    bodies whose nearest other is not certain (the cached one and a changed one at exactly the same
    distance: SolidCraft's choice between them is its own), which the next plan_call forces."""
    if FULL in fresh:
        return fresh[FULL], None
    if any(r["truncated"] for r in fresh.values()):
        return None, FULL
    gone = C | F
    out = {"truncated": False}
    for field in PAIR_LISTS:
        keep = [e for e in rec["result"][field] if e.get("a") not in gone and e.get("b") not in gone]
        source = {}
        for part in ("p1", "p2"):                     # a call of a list against itself meets a changed pair in both
            for e in fresh.get(part, {}).get(field, []):
                if source.setdefault(frozenset((e.get("a"), e.get("b"))), part) == part:
                    keep.append(e)
        out[field] = keep
    out["nearest"], again = {}, set()
    if "nearest" in params:
        new = fresh.get("p2", {}).get("nearest", {})
        for b in bodies:
            if b in F:
                got = fresh["p1"]["nearest"].get(b, [])
            else:
                got = rec["result"]["nearest"][b]
                if new.get(b):
                    d0, d1 = got[0]["distance_mm"], new[b][0]["distance_mm"]
                    if d1 < d0:
                        got = new[b]
                    elif d1 == d0 and new[b][0]["body"] != got[0]["body"]:
                        again.add(b)
            if got:
                out["nearest"][b] = got
    return (None, again) if again else (tidy(out), None)


class Calls:
    """What a product asks at each pose: kinds(i) the calls at pose i in order, params(kind) what a
    call asks for besides its two lists (a cached result's key), command(kind, bodies, against) the
    inspect.clearance command. The default command is inspect.clearance with the two lists and params."""

    def kinds(self, i):
        raise NotImplementedError

    def params(self, kind):
        raise NotImplementedError

    def command(self, kind, bodies, against):
        params = {"bodies": bodies, "against": against}
        params.update(self.params(kind))
        return {"command": "inspect.clearance", "params": params}


def settle(n_poses, calls, sides, hashes, recs, runner, on_final=None):
    """Every call's result at every pose. `calls` is a Calls; `sides` maps each kind to its
    (bodies, against); `recs` is, per pose, its cached {call: record} (None for all: no cache);
    `runner(work)` runs [(pose index, [(call, part, command)])] and yields {(pose, call): {part:
    tidy result}} for each chunk of poses as it returns, every call of a pose in one chunk (a plain
    dict is taken as one chunk). `on_final(i, {call: result})` is called once for each pose, as soon
    as every one of its calls is final: in the first round, or after the second-round check of an
    exact `nearest` tie. Returns ({(pose, call): result}, counts): counts of calls "reused" whole,
    "part" re-checked and run in "full", and of body pairs, "pairs" in all and "checked" by SolidCraft."""
    keys = [(i, k) for i in range(n_poses) for k in calls.kinds(i)]
    order = {key: n for n, key in enumerate(keys)}
    final, force, counts, kind_of = {}, {}, collections.Counter(), {}
    left = collections.Counter(i for i, _ in keys)          # calls of pose i not yet final
    todo = keys
    while todo:
        plans, work, again = {}, collections.OrderedDict(), []
        for i, k in todo:
            bodies, against = sides[k]
            rec = recs[i].get(k) if recs else None
            C, F, parts = plan_call(calls.params(k), bodies, against, hashes, rec, force.get((i, k), ()))
            plans[(i, k)] = (rec, C, F)
            for part, bs, ag in parts:
                work.setdefault(i, []).append((k, part, calls.command(k, bs, ag)))
                counts["checked"] += len(bs) * len(ag)
            kind_of[(i, k)] = "full" if C is None else "part" if parts or (i, k) in force else "reused"

        def take(i, k, fresh):
            rec, C, F = plans.pop((i, k))
            got, more = merge_call(calls.params(k), sides[k][0], rec, C, F, fresh)
            if got is None:
                force[(i, k)] = FULL if more == FULL else set(force.get((i, k), ())) | more
                again.append((i, k))
                return
            final[(i, k)] = got
            left[i] -= 1
            if not left[i] and on_final:
                on_final(i, {c: final[(i, c)] for c in calls.kinds(i)})

        by_pose = collections.defaultdict(list)
        for i, k in plans:
            by_pose[i].append(k)
        for i in [i for i in by_pose if i not in work]:        # nothing to ask SolidCraft for
            for k in by_pose[i]:
                take(i, k, {})
        if work:
            waiting = set(work)
            chunks = runner(list(work.items()))
            for fresh in [chunks] if isinstance(chunks, dict) else chunks:
                for i in sorted({i for i, _ in fresh} & waiting):
                    waiting.discard(i)
                    for k in by_pose[i]:
                        take(i, k, fresh.get((i, k), {}))
            for i in sorted(waiting):                          # a pose no chunk returned
                for k in by_pose[i]:
                    take(i, k, {})
        todo = sorted(set(again), key=order.get)
    for i, k in keys:
        counts[kind_of[(i, k)]] += 1
        counts["pairs"] += len(sides[k][0]) * len(sides[k][1])
    return final, counts


def sweep(machine, poses, calls, sides, hashes, cache, jobs, script, drives, file, run_one,
          chunk_poses=CHUNK_POSES, may_save=lambda: True):
    """The pose sweep: asks SolidCraft for what the cache lacks, in chunks of at most `chunk_poses`
    poses through `jobs` workers (deal(), run_pool()), files every call's result in the sweep's order
    (pose by pose, each pose's calls in calls.kinds() order) through `file(i, kind, result)`, and saves
    each pose's new records as soon as all its calls are final, so a sweep cut off part-way keeps the
    poses it finished. `script(poses, work)` writes a chunk's commands and plan (drive_script's
    form); `drives(data, n_build, plan)` reads a run's joint drives and timings; nothing more is saved
    once `may_save()` is false (a drive that did not land). Returns (wall s, commands run, counts)."""
    recs = [cache.load(p) for p in poses] if cache else None
    spent = [0.0, 0]
    nb = len(machine)

    def runner(work):
        t0 = time.time()
        chunks = [script(poses, part) for part in deal(work, jobs, chunk_poses)]
        for n, (k, (data, _)) in enumerate(run_pool(machine, [c for c, _ in chunks], jobs, run_one)):
            cmds, plan = chunks[k]
            if n:                                    # one model build a round, as one process's
                data = dict(data, timings=[t for t in data.get("timings", []) if t["index"] >= nb])
            drives(data, nb, plan)
            spent[1] += len(cmds) + (0 if n else nb)
            out = collections.defaultdict(dict)
            for (kind, i, part, _), r in zip(plan, data["results"][nb:]):
                if kind != "drive":
                    out[(i, kind)][part or FULL] = tidy(r)
            yield out
        spent[0] += time.time() - t0

    def on_final(i, got):
        if not cache or not may_save():
            return
        old = dict(recs[i])
        old.update({k: record(calls.params(k), sides[k][0], sides[k][1], hashes, r)
                    for k, r in got.items() if not r["truncated"]})  # another sweep's once-only call stays
        if old != recs[i]:
            cache.save(poses[i], old)

    final, counts = settle(len(poses), calls, sides, hashes, recs, runner, on_final)
    for i in range(len(poses)):
        for k in calls.kinds(i):
            file(i, k, final[(i, k)])
    return spent[0], spent[1], counts


def cache_note(counts, n_calls):
    return ("%d of %d calls reused whole, %d re-checked in part, %d run in full; "
            "SolidCraft was asked for %d of %d body pairs"
            % (counts["reused"], n_calls, counts["part"], counts["full"], counts["checked"], counts["pairs"]))


# ---------------------------------------------------------------------------------------------
# Brackets: a pair the CLI could not judge, checked again at neighbour values of one joint
# ---------------------------------------------------------------------------------------------
def bracket_fresh(data, n_build, plan):
    """One bracket run's checks: {(target, side): tidy result}, None where a drive before the
    check did not land. `plan` is [("drive", None, axis, value) or ("bracket", target, side, value)]."""
    landed, out = {}, {}                         # axis -> its last drive landed
    for (kind, tgt, side, want), r in zip(plan, data["results"][n_build:]):
        if kind == "drive":
            got = [v["value"] for v in r.get("values", [])]
            landed[side] = len(got) == 1 and abs((got[0] - want + 180.0) % 360.0 - 180.0) < 1e-6
        else:
            out[(tgt, side)] = tidy(r) if all(landed.values()) else None
    return out


def bracket_key(call, key, value):
    """A bracket check's name in its pose's cache file: the call, the pair and the joint value."""
    return json.dumps([call, key[0], key[1], value])


# ---------------------------------------------------------------------------------------------
# Two reports of one model
# ---------------------------------------------------------------------------------------------
RUN_LINE = re.compile(r"^(Generated by .* \d+ poses), \d+ commands; the run took .*\.$")
GRID_HEAD = "| grid | fixed | varied | poses | sweep s |"
CACHE_LINE = "- Result cache: "
STAMP = re.compile(r"^- Tier: (quick|cached|full); model ([0-9a-f]{12,64})\.$")


def untimed(text, run_line=RUN_LINE, grid_head=GRID_HEAD, cache_line=CACHE_LINE):
    """A report with what two sweeps of one model may differ in set aside: in its first paragraph
    the command counts and the times (a cached sweep runs fewer commands), the pose grids table's last
    column, the line on the result cache and the tier line. Every other line is kept as it is, so two
    reports agree when their untimed texts are equal. A report without the first paragraph or the
    table is refused, not compared."""
    out, found, grid = [], set(), False
    for line in text.splitlines():
        m = run_line.match(line)
        if m:
            line = m.group(1) + "."
            found.add("run")
        elif line == grid_head:
            grid = True
            found.add("grid")
        elif grid and line.startswith("|"):
            if not line.startswith("|---"):
                line = line.rsplit(" | ", 1)[0] + " |"
        elif line.startswith(cache_line) or STAMP.match(line):
            continue
        else:
            grid = False
        out.append(line)
    if found != {"run", "grid"}:
        raise ValueError("not a clearance report: no %s" % " and no ".join(
            n for k, n in (("run", "'the run took' paragraph"), ("grid", "pose grids table")) if k not in found))
    return "\n".join(out) + "\n"


def differences(a, b, names=("a", "b"), **kw):
    """The lines in which two reports differ once their times are set aside, as a unified diff
    without context; empty when they agree."""
    return list(difflib.unified_diff(untimed(a, **kw).splitlines(), untimed(b, **kw).splitlines(),
                                     names[0], names[1], n=0, lineterm=""))


def compare(path_a, path_b, w=print, **kw):
    """0 when the two report files agree apart from their times, else 1 with the lines."""
    texts = []
    for path in (path_a, path_b):
        with open(path, encoding="utf-8") as f:
            texts.append(f.read())
    d = differences(texts[0], texts[1], (path_a, path_b), **kw)
    for line in d:
        w(line)
    n = sum(1 for x in d if x.startswith("@@"))
    w("the two reports agree apart from their times, command counts and result-cache line" if not d
      else "the two reports differ in %d places beyond their times, command counts and result-cache line" % n)
    return 1 if d else 0


# ---------------------------------------------------------------------------------------------
# Tiers
# ---------------------------------------------------------------------------------------------
def stamp(tier, model):
    """The report line that says which tier ran on which model (a hash of every body's hash)."""
    if tier not in TIERS:
        raise ValueError("tier %r is not one of %s" % (tier, ", ".join(TIERS)))
    return "- Tier: %s; model %s." % (tier, model)


def read_stamp(text):
    """(tier, model) from a report's tier line, or None when it has none."""
    for line in text.splitlines():
        m = STAMP.match(line)
        if m:
            return m.group(1), m.group(2)
    return None


def model_hash(hashes):
    """One hash for a model from its bodies' hashes ({body: hash}): what a release's full report must match."""
    return hashlib.sha256(json.dumps(sorted(hashes.items())).encode()).hexdigest()[:16]
