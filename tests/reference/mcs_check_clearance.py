# -*- coding: utf-8 -*-
"""MCS's clearance-sweep engine, from MDGammage/mcs-v2 266628b cad/3d/check_clearance.py: the functions
pack-solidcraft's sweep module takes over, copied verbatim as the reference the pack must match. Code only:
none of MCS's model, grids or values. The globals they read (AXES, joints, MIN_VOLUME, NEAR_MM, OPTICAL)
are set by the tests. Do not edit: a change here is a change to what the pack is held to."""
import collections
import difflib
import itertools
import json
import math
import re

SOURCE_COMMIT = "266628b"
AXES = ()
MIN_VOLUME = None
NEAR_MM = None
OPTICAL = ()


def joints():
    raise NotImplementedError("set by the test")


def _gap(a, b):
    """Least distance between two boxes [[x, y, z] min, [x, y, z] max], mm (0 where they touch)."""
    g = [max(b[0][i] - a[1][i], a[0][i] - b[1][i], 0.0) for i in range(3)]
    return math.sqrt(sum(x * x for x in g))


def _sweep_box(box, j):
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
        raise SystemExit("check_clearance: joint %s has type %r, which _sweep_box() cannot bound" % (j.name, j.type))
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


def stage_reach(chain, boxes, comp, stage_joints):
    """Per stage component, a box holding its bodies at every pose the joints allow: their home box
    swept by the joint carrying the component, then by each joint above it out to the base (the
    chain's motions compose leaf first, each about its axis at home). The base's box is its home box."""
    up = {j.child: j for j in stage_joints}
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
            box = _sweep_box(box, up[k])
            k = up[k].parent
        out[c] = box
    return out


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


CALL_EXTRA = {"a": {"nearest": 1}, "b": {"skip_within": "occurrence"}, "c": {}, "d": {"nearest": 1}}
FULL = "full"                         # a call issued whole, as the sweep issued every call before the cache


def call_sides(moving, chain, others):
    """Per call, its `bodies` and its `against`, as the module docstring states them."""
    fixed = [b for b in chain if b not in set(moving)]
    return {"a": (moving, others), "b": (moving, chain), "c": (moving, list(OPTICAL)),
            "d": (fixed, others)}


def call_params(kind):
    """What a call asks for besides its two body lists; part of a cached result's key."""
    return dict(CALL_EXTRA[kind], min_volume=MIN_VOLUME, clearance=NEAR_MM)


def clearance_cmd(kind, bodies, against):
    params = {"bodies": bodies, "against": against}
    params.update(call_params(kind))
    return {"command": "inspect.clearance", "params": params}


def call_kinds(i):
    """The calls at pose i: (a), (b), (c), and call (d) for the fixed stage base once, at the
    first pose."""
    return ("a", "b", "c", "d") if i == 0 else ("a", "b", "c")


def full_work(poses, moving, chain, others):
    """Every pose with every call issued whole: [(pose index, [(call, part, command)])]."""
    sides = call_sides(moving, chain, others)
    return [(i, [(k, None, clearance_cmd(k, *sides[k])) for k in call_kinds(i)])
            for i in range(len(poses))]


def sweep_commands(poses, work):
    """For each pose of `work` ([(pose index, [(call, part, command)])], in order): joint.drive
    for each joint whose value changes (all five at the first), then its clearance calls. Returns
    the commands and, per command, what it is for: ("drive", pose, axis, value) or (call, pose,
    part, None), part None for a call issued whole."""
    j = joints()
    cmds, plan, now = [], [], {}
    for i, calls in work:
        p = poses[i]
        for k in AXES:
            val = getattr(p, k)
            if now.get(k) != val:
                cmds.append({"command": "joint.drive",
                             "params": {"joint": j[k].name, "value": val, "quiet": True}})
                plan.append(("drive", i, k, val))
                now[k] = val
        for kind, part, cmd in calls:
            cmds.append(cmd)
            plan.append((kind, i, part, None))
    return cmds, plan


def deal(work, jobs, chunk_poses):
    """`work` dealt round-robin into chunks (chunk c takes items c, c + n, ...): at least `jobs`
    of them, and none of more than `chunk_poses` items. Round-robin spreads the costly tilt and
    spray grids across the chunks."""
    n = max(min(jobs, len(work)), -(-len(work) // max(1, chunk_poses)))
    return [work[c::n] for c in range(n)]


PAIR_LISTS = ("overlaps", "near", "unchecked")


def tidy(r):
    """The parts of an inspect.clearance result the sweep reads, in an order that does not depend
    on the call that gave them: overlaps and unchecked pairs by name, near pairs by distance then
    name, nearest by body. A --no-cache sweep files its results through this too, so a cached
    sweep and an uncached one file the same entries in the same order."""
    names = lambda e: (e.get("a") or "", e.get("b") or "")                    # noqa: E731
    return {"overlaps": sorted(r.get("overlaps") or [], key=names),
            "near": sorted(r.get("near") or [], key=lambda e: (e["distance_mm"],) + names(e)),
            "unchecked": sorted(r.get("unchecked") or [], key=names),
            "nearest": {b: list(lst[:1]) for b, lst in sorted((r.get("nearest") or {}).items())},
            "truncated": bool(r.get("truncated"))}


def record(kind, bodies, against, hashes, result):
    return {"params": call_params(kind), "bodies": {b: hashes[b] for b in bodies},
            "against": {b: hashes[b] for b in against}, "result": result}


def changed(kind, bodies, against, hashes, rec):
    """The bodies of a call whose cached entries cannot be reused: a hash that differs, a body the
    record lacks on that side, a body that has left. None when the record cannot be used at all."""
    if not rec or rec.get("params") != call_params(kind):
        return None
    if any(not e.get("a") or not e.get("b") for e in rec["result"]["unchecked"]):
        return None                                  # an entry that names no pair cannot be placed
    out = set()
    for side, now in (("bodies", bodies), ("against", against)):
        was = rec[side]
        out.update(b for b in now if was.get(b) != hashes[b])
        out.update(set(was) - set(now))
    return out


def plan_call(kind, bodies, against, hashes, rec, force=()):
    """What to ask SolidCraft for one call at one pose. Returns (C, F, parts): C the changed
    bodies, F the bodies of `bodies` checked again against all of `against`, and parts
    [(part, bodies, against)]:
      FULL  the whole call (no usable record, or `force` is FULL);
      "p1"  F against everything: the changed bodies of `bodies`, those in `force`, and for a call
            with `nearest` any body whose cached nearest other changed or left;
      "p2"  the rest of `bodies` against the changed bodies of `against`.
    No part when nothing changed."""
    C = None if force == FULL else changed(kind, bodies, against, hashes, rec)
    if C is None:
        return None, None, [(FULL, bodies, against)]
    F = {b for b in bodies if b in C or b in force}
    if "nearest" in CALL_EXTRA[kind]:
        near = rec["result"]["nearest"]
        F.update(b for b in bodies if not near.get(b) or near[b][0]["body"] in C)
    first = [b for b in bodies if b in F]
    rest = [b for b in bodies if b not in F]
    hot = [b for b in against if b in C]
    parts = [("p1", first, against)] if first else []
    if rest and hot:
        parts.append(("p2", rest, hot))
    return C, F, parts


def merge_call(kind, bodies, rec, C, F, fresh):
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
        for part in ("p1", "p2"):                     # call (b) meets a changed pair in both parts
            for e in fresh.get(part, {}).get(field, []):
                if source.setdefault(frozenset((e.get("a"), e.get("b"))), part) == part:
                    keep.append(e)
        out[field] = keep
    out["nearest"], again = {}, set()
    if "nearest" in CALL_EXTRA[kind]:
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


def settle(n_poses, sides, hashes, recs, runner, on_final=None):
    """Every call's result at every pose. `recs` is, per pose, its cached {call: record} (None for
    all: no cache); `runner(work)` runs [(pose index, [(call, part, command)])] and yields
    {(pose, call): {part: tidy result}} for each chunk of poses as it returns, every call of a pose
    in one chunk (a plain dict is taken as one chunk). `on_final(i, {call: result})` is called once
    for each pose, as soon as every one of its calls is final: in the first round, or after the
    second-round check of an exact `nearest` tie. Returns ({(pose, call): result}, counts): counts
    of calls "reused" whole, "part" re-checked and run in "full", and of body pairs, "pairs" in all
    and "checked" by SolidCraft."""
    keys = [(i, k) for i in range(n_poses) for k in call_kinds(i)]
    order = {key: n for n, key in enumerate(keys)}
    final, force, counts, kind_of = {}, {}, collections.Counter(), {}
    left = collections.Counter(i for i, _ in keys)          # calls of pose i not yet final
    todo = keys
    while todo:
        plans, work, again = {}, collections.OrderedDict(), []
        for i, k in todo:
            bodies, against = sides[k]
            rec = recs[i].get(k) if recs else None
            C, F, parts = plan_call(k, bodies, against, hashes, rec, force.get((i, k), ()))
            plans[(i, k)] = (rec, C, F)
            for part, bs, ag in parts:
                work.setdefault(i, []).append((k, part, clearance_cmd(k, bs, ag)))
                counts["checked"] += len(bs) * len(ag)
            kind_of[(i, k)] = "full" if C is None else "part" if parts or (i, k) in force else "reused"

        def take(i, k, fresh):
            rec, C, F = plans.pop((i, k))
            got, more = merge_call(k, sides[k][0], rec, C, F, fresh)
            if got is None:
                force[(i, k)] = FULL if more == FULL else set(force.get((i, k), ())) | more
                again.append((i, k))
                return
            final[(i, k)] = got
            left[i] -= 1
            if not left[i] and on_final:
                on_final(i, {c: final[(i, c)] for c in call_kinds(i)})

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


def bracket_fresh(data, n_build, plan):
    """One bracket run's checks: {(target, side): tidy result}, None where a drive before the
    check did not land."""
    landed, out = {}, {}                         # axis -> its last drive landed
    for (kind, tgt, side, want), r in zip(plan, data["results"][n_build:]):
        if kind == "drive":
            got = [v["value"] for v in r.get("values", [])]
            landed[side] = len(got) == 1 and abs((got[0] - want + 180.0) % 360.0 - 180.0) < 1e-6
        else:
            out[(tgt, side)] = tidy(r) if all(landed.values()) else None
    return out


def bracket_key(call, key, a):
    """A bracket check's name in its pose's cache file: the call, the pair and the tilt."""
    return json.dumps([call, key[0], key[1], a])


RUN_LINE = re.compile(r"^(Generated by .* \d+ poses), \d+ commands; the run took .*\.$")
GRID_HEAD = "| grid | fixed | varied | poses | sweep s |"
CACHE_LINE = "- Result cache: "


def untimed(text):
    """A report with what two sweeps of one model may differ in set aside: in its first paragraph
    the command counts and the times (a cached sweep runs fewer commands, and none for a bracket it
    reuses whole), the Pose grids table's last column, and the Checks line on the result cache.
    Every other line is kept as it is, so two reports agree when their untimed texts are equal
    (design D4). A report without the first paragraph or the table is refused, not compared."""
    out, found, grid = [], set(), False
    for line in text.splitlines():
        m = RUN_LINE.match(line)
        if m:
            line = m.group(1) + "."
            found.add("run")
        elif line == GRID_HEAD:
            grid = True
            found.add("grid")
        elif grid and line.startswith("|"):
            if not line.startswith("|---"):
                line = line.rsplit(" | ", 1)[0] + " |"
        elif line.startswith(CACHE_LINE):
            continue
        else:
            grid = False
        out.append(line)
    if found != {"run", "grid"}:
        raise ValueError("not a clearance report: no %s" % " and no ".join(
            n for k, n in (("run", "'the run took' paragraph"), ("grid", "Pose grids table")) if k not in found))
    return "\n".join(out) + "\n"


def differences(a, b, names=("a", "b")):
    """The lines in which two reports differ once their times are set aside, as a unified diff
    without context; empty when they agree."""
    return list(difflib.unified_diff(untimed(a).splitlines(), untimed(b).splitlines(),
                                     names[0], names[1], n=0, lineterm=""))
