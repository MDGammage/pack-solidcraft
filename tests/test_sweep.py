"""sweep: the clearance-sweep engine matches MCS's code it replaces (tests/reference/mcs_check_clearance.py) on a
made-up machine, its cache files keep their names, and its tiers stamp a report. No model, no solidcraft-cli."""
import collections
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from solidcraft_pack import sweep  # noqa: E402
from tests.reference import mcs_check_clearance as ref  # noqa: E402

Joint = collections.namedtuple("Joint", "name type axis point limits parent child")
Pose = collections.namedtuple("Pose", "grid X Y A")

# A made-up machine: a carriage on X, a slide on Y on it, a table tilting about X on that.
JOINTS = [Joint("ax-X", "slider", (1, 0, 0), (0, 0, 0), (-100.0, 150.0), "base", "carriage"),
          Joint("ax-Y", "slider", (0, 1, 0), (0, 0, 0), (-40.0, 40.0), "carriage", "slide"),
          Joint("ax-A", "revolute", (1, 0, 0), (0, 0, 50), (-90.0, 30.0), "slide", "table")]
CHAIN = ["base plate", "carriage block", "slide block", "table top", "table rim"]
COMP = {"base plate": "base", "carriage block": "carriage", "slide block": "slide",
        "table top": "table", "table rim": "table"}
BOXES = {"base plate": [[-200, -100, -20], [200, 100, 0]], "carriage block": [[-30, -30, 0], [30, 30, 20]],
         "slide block": [[-20, -20, 20], [20, 20, 40]], "table top": [[-50, -50, 40], [50, 50, 50]],
         "table rim": [[-55, -55, 50], [55, 55, 55]], "wall": [[300, -200, -50], [320, 200, 300]],
         "far wall": [[900, -200, -50], [920, 200, 300]], "roof": [[-300, -300, 290], [300, 300, 300]]}
AXES = ("X", "Y", "A")


def joint_of(k):
    return {j.name.split("-")[-1]: j for j in JOINTS}[k]


def setup_ref():
    ref.AXES = AXES
    ref.MIN_VOLUME = 1.0
    ref.NEAR_MM = 250.0
    ref.OPTICAL = ("keep-out",)
    ref.joints = lambda: {k: joint_of(k) for k in AXES}


class Calls(sweep.Calls):
    def kinds(self, i):
        return ref.call_kinds(i)

    def params(self, kind):
        return ref.call_params(kind)

    def command(self, kind, bodies, against):
        return ref.clearance_cmd(kind, bodies, against)


def fake_result(rng, bodies, against, nearest):
    """A made-up inspect.clearance answer: some overlaps, some near pairs, a nearest per body."""
    pairs = [(a, b) for a in bodies for b in against if a != b]
    rng.shuffle(pairs)
    out = {"overlaps": [{"a": a, "b": b, "volume_mm3": rng.choice([2.0, 7.5])} for a, b in pairs[:1]],
           "near": [{"a": a, "b": b, "distance_mm": rng.choice([0.0, 3.0, 12.5, 40.0])} for a, b in pairs[1:4]],
           "unchecked": [], "truncated": False}
    if nearest:
        out["nearest"] = {a: [{"body": b, "distance_mm": rng.choice([1.0, 5.0, 9.0])}]
                          for a in bodies for b in [rng.choice([x for x in against if x != a] or [a])]}
    return out


class Grids(unittest.TestCase):
    def test_steps_match(self):
        for lo, hi, st in ((-90.0, 30.0, 5.0), (0.0, 345.0, 15.0), (12.0, 80.0, 25.0), (-3.0, -1.0, 0.7), (-7.0, 10.0, 4.0)):
            self.assertEqual(sweep.steps(lo, hi, st), ref.steps(lo, hi, st))


class Reach(unittest.TestCase):
    def test_sweep_box_and_reach_match(self):
        for j in JOINTS:
            for b in BOXES.values():
                self.assertEqual(sweep.sweep_box(b, j), ref._sweep_box(b, j))
        self.assertEqual(sweep.reach(CHAIN, BOXES, COMP, JOINTS), ref.stage_reach(CHAIN, BOXES, COMP, JOINTS))

    def test_beyond_leaves_out_only_the_far_body(self):
        boxes = list(sweep.reach(CHAIN, BOXES, COMP, JOINTS).values())
        kept, left = sweep.beyond(["wall", "far wall", "roof", "no box"], boxes, BOXES, 250.0)
        self.assertEqual((kept, left), (["wall", "roof", "no box"], ["far wall"]))
        for a in BOXES.values():
            for b in BOXES.values():
                self.assertEqual(sweep.gap(a, b), ref._gap(a, b))

    def test_an_unknown_joint_type_stops(self):
        with self.assertRaises(SystemExit):
            sweep.sweep_box(BOXES["table top"], JOINTS[0]._replace(type="ball"))


class Script(unittest.TestCase):
    def setUp(self):
        setup_ref()

    def test_drive_script_and_deal_match(self):
        poses = [Pose("g", x, y, a) for x in (-100.0, 0.0) for y in (0.0, 40.0) for a in (-90.0, 0.0)]
        moving, others = ["slide block", "table top"], ["wall", "roof"]
        work = ref.full_work(poses, moving, CHAIN, others)
        self.assertEqual(sweep.drive_script(poses, work, AXES, lambda k: joint_of(k).name),
                         ref.sweep_commands(poses, work))
        for jobs in (1, 3, 12):
            for size in (2, 3, 33):
                self.assertEqual(sweep.deal(work, jobs, size), ref.deal(work, jobs, size))


class Settle(unittest.TestCase):
    """settle() with no cache, and again with a cache in which one body changed, gives what MCS's gave."""

    def setUp(self):
        setup_ref()
        self.moving, self.others = ["slide block", "table top", "table rim"], ["wall", "roof", "keep-out"]
        self.sides = ref.call_sides(self.moving, CHAIN, self.others)

    def runner(self, seed):
        def run(work):
            rng = random.Random(seed)
            out = {}
            for i, calls in work:
                for kind, part, cmd in calls:
                    p = cmd["params"]
                    out.setdefault((i, kind), {})[part or ref.FULL] = ref.tidy(
                        fake_result(rng, p["bodies"], p["against"], "nearest" in p))
            return out
        return run

    def both(self, hashes, recs, seed):
        got = sweep.settle(4, Calls(), self.sides, hashes, recs, self.runner(seed))
        want = ref.settle(4, self.sides, hashes, recs, self.runner(seed))
        self.assertEqual(got, want)
        return got

    def test_settle_matches_with_and_without_a_cache(self):
        hashes = {b: "h-" + b for b in set(CHAIN) | set(self.others)}
        final, counts = self.both(hashes, None, 1)
        self.assertEqual(counts["full"], len(final))
        recs = [{k: ref.record(k, self.sides[k][0], self.sides[k][1], hashes, final[(i, k)])
                 for k in ref.call_kinds(i)} for i in range(4)]
        for i in range(4):
            for k in ref.call_kinds(i):
                self.assertEqual(recs[i][k], sweep.record(ref.call_params(k), self.sides[k][0], self.sides[k][1],
                                                          hashes, final[(i, k)]))
        moved = dict(hashes, **{"table rim": "h-new"})
        _, counts = self.both(moved, recs, 2)
        self.assertGreater(counts["part"], 0)
        self.assertEqual(counts["full"], 0)

    def test_plan_and_merge_match_call_by_call(self):
        hashes = {b: "h-" + b for b in set(CHAIN) | set(self.others)}
        final, _ = ref.settle(4, self.sides, hashes, None, self.runner(3))
        moved = dict(hashes, **{"wall": "h-moved", "table top": "h-moved"})
        rng = random.Random(4)
        for (i, k), r in final.items():
            rec = ref.record(k, self.sides[k][0], self.sides[k][1], hashes, r)
            got = sweep.plan_call(ref.call_params(k), *self.sides[k], moved, rec)
            self.assertEqual(got, ref.plan_call(k, *self.sides[k], moved, rec))
            C, F, parts = got
            fresh = {part: ref.tidy(fake_result(rng, bs, ag, "nearest" in ref.call_params(k)))
                     for part, bs, ag in parts}
            self.assertEqual(sweep.merge_call(ref.call_params(k), self.sides[k][0], rec, C, F, fresh),
                             ref.merge_call(k, self.sides[k][0], rec, C, F, fresh))


class CacheFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_a_pose_keeps_its_file_name_and_reads_back(self):
        c = sweep.Cache(self.tmp, "0.53.0", lambda p: [p.X, p.Y, p.A])
        p = Pose("g", 1.5, -40.0, 0.0)
        self.assertEqual(c.dir, os.path.join(self.tmp, "v1-0.53.0"))
        # MCS's name for a pose's file: the first 20 hex of sha256 of its values as JSON
        self.assertEqual(os.path.basename(c.path(p, ".bracket")),
                         hashlib.sha256(json.dumps([1.5, -40.0, 0.0]).encode()).hexdigest()[:20] + ".bracket.json.gz")
        self.assertEqual(c.load(p), {})
        c.save(p, {"a": {"x": 1}})
        self.assertEqual(c.load(p), {"a": {"x": 1}})
        c.save_bracket(p, {"k": 2})
        self.assertEqual(c.load_bracket(p), {"k": 2})
        other = sweep.Cache(self.tmp, "0.53.0", lambda q: [q.X, q.Y, q.A, 0.0])
        self.assertEqual(other.load(p), {})     # a file whose pose differs is not read


class Pool(unittest.TestCase):
    """run_pool(): every chunk run once, at most `jobs` at a time, and no result kept once yielded."""

    def test_every_chunk_once_and_never_more_than_jobs_at_once(self):
        import threading
        import time
        lock, now, most, seen = threading.Lock(), [0], [0], []

        def run_one(cmds):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.01)
            with lock:
                now[0] -= 1
            return {"results": list(cmds)}, 0.0

        chunks = [[k] for k in range(9)]
        for k, (data, _) in sweep.run_pool(["m"], chunks, 3, run_one):
            seen.append(k)
            self.assertEqual(data["results"], ["m", k])
        self.assertEqual(sorted(seen), list(range(9)))
        self.assertLessEqual(most[0], 3)

    def test_a_yielded_result_is_not_held_by_the_pool(self):
        # 2026-12-10: the pool kept every finished future, so MCS's full sweep held every chunk's
        # raw result to the end and ran out of memory. A result the caller lets go must be freed.
        import gc
        import weakref

        class Result(dict):
            pass

        refs = []

        def run_one(cmds):
            r = Result(results=list(cmds))
            refs.append(weakref.ref(r))
            return r, 0.0

        pool = sweep.run_pool([], [[k] for k in range(6)], 2, run_one)
        for n, (k, data) in enumerate(pool):
            del data
            if n == 3:
                gc.collect()
                self.assertTrue(sum(r() is not None for r in refs[:3]) <= 1,
                                "results already yielded are still held: %d" % sum(r() is not None for r in refs))
        gc.collect()
        self.assertEqual([r() for r in refs], [None] * 6)


    def test_a_chunk_short_of_memory_runs_again_on_one_fewer_worker(self):
        # 2026-12-12: MCS's release sweep died three times at 92 to 97 % because one solidcraft-cli
        # found 239 MiB free against the 256 it needs, and run() ended the whole sweep.
        import threading
        import time
        lock, now, most, calls = threading.Lock(), [0], [], []

        def run_one(cmds):
            k = cmds[-1]
            with lock:
                calls.append(k)
                now[0] += 1
                tries = calls.count(k)
            try:
                time.sleep(0.01)
                if k == 2 and tries == 1:
                    raise sweep.MemoryShort("not enough available memory")
                with lock:
                    most.append((len(calls), now[0]))
                return {"results": list(cmds)}, 0.0
            finally:
                with lock:
                    now[0] -= 1

        seen = [k for k, _ in sweep.run_pool(["m"], [[k] for k in range(8)], 3, run_one)]
        self.assertEqual(sorted(seen), list(range(8)))
        self.assertEqual(calls.count(2), 2)
        after = [n for at, n in most if at > calls.index(2) + 3]
        self.assertTrue(after and max(after) <= 2, "still %s at once after the shortfall" % after)

    def test_a_chunk_short_of_memory_on_one_worker_ends_the_sweep(self):
        def run_one(cmds):
            raise sweep.MemoryShort("not enough available memory")

        with self.assertRaises(SystemExit) as e:
            list(sweep.run_pool([], [[0], [1]], 2, run_one))
        self.assertIn("one worker", str(e.exception.code))

    def test_run_names_a_memory_shortfall_and_exits_on_anything_else(self):
        import stat
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        cli = os.path.join(d, "cli")
        for text, kind in (("error: step 3 (inspect.clearance): invalid parameters for `inspect.clearance`: "
                            "not enough available memory (239 MiB available, need at least 256 MiB)",
                            sweep.MemoryShort),
                           ("error: step 3: no such body", SystemExit)):
            with open(cli, "w") as f:
                f.write("#!/bin/sh\necho '%s' >&2\nexit 1\n" % text.replace("`", ""))
            os.chmod(cli, os.stat(cli).st_mode | stat.S_IEXEC)
            with self.assertRaises(kind):
                sweep.run(cli, [{"command": "x"}], d)


class Sweep(unittest.TestCase):
    """sweep(): every call filed in order, and each pose's records saved for the next run, which asks nothing."""

    def setUp(self):
        setup_ref()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_a_second_sweep_reuses_every_call(self):
        poses = [Pose("g", x, 0.0, a) for x in (-100.0, 150.0) for a in (-90.0, 0.0, 30.0)]
        sides = ref.call_sides(["table top"], CHAIN, ["wall", "roof"])
        hashes = {b: "h-" + b for b in set(CHAIN) | {"wall", "roof", "keep-out"}}
        cache = sweep.Cache(self.tmp, "0.53.0", lambda p: [p.X, p.Y, p.A])
        ran = []

        def run_one(commands):
            ran.append(len(commands))
            rng = random.Random(len(commands))
            res = [{"values": [{"value": c["params"]["value"]}]} if c["command"] == "joint.drive" else
                   fake_result(rng, c["params"]["bodies"], c["params"]["against"], "nearest" in c["params"])
                   if c["command"] == "inspect.clearance" else {} for c in commands]
            return {"results": res, "timings": []}, 0.1

        script = lambda ps, work: sweep.drive_script(ps, work, AXES, lambda k: joint_of(k).name)  # noqa: E731
        for n in (1, 2):
            filed = []
            _, cmds, counts = sweep.sweep([{"command": "build"}], poses, Calls(), sides, hashes, cache, 2, script,
                                          lambda d, nb, plan: None, lambda i, k, r: filed.append((i, k)), run_one,
                                          chunk_poses=2)
            self.assertEqual(filed, [(i, k) for i in range(len(poses)) for k in ref.call_kinds(i)])
            if n == 1:
                self.assertEqual(counts["full"], len(filed))
                self.assertEqual(len(ran), 3)
            else:
                self.assertEqual((counts["reused"], cmds, len(ran)), (len(filed), 0, 3))

    def test_nothing_is_saved_once_a_drive_failed(self):
        poses = [Pose("g", 0.0, 0.0, a) for a in (-90.0, 0.0)]
        sides = ref.call_sides(["table top"], CHAIN, ["wall"])
        hashes = {b: "h-" + b for b in set(CHAIN) | {"wall", "keep-out"}}
        cache = sweep.Cache(self.tmp, "0.53.0", lambda p: [p.X, p.Y, p.A])
        run_one = lambda cmds: ({"results": [{} for _ in cmds], "timings": []}, 0.0)  # noqa: E731
        script = lambda ps, work: sweep.drive_script(ps, work, AXES, lambda k: joint_of(k).name)  # noqa: E731
        sweep.sweep([], poses, Calls(), sides, hashes, cache, 1, script, lambda *a: None, lambda *a: None, run_one,
                    may_save=lambda: False)
        self.assertFalse(os.path.exists(cache.dir))


class Brackets(unittest.TestCase):
    def test_bracket_fresh_and_key_match(self):
        plan = [("drive", None, "A", 10.0), ("bracket", ("a", ("x", "y"), 0), (-1, 0.5), 10.0),
                ("drive", None, "A", 12.0), ("bracket", ("a", ("x", "y"), 0), (1, 0.5), 12.0)]
        data = {"results": [{}, {"values": [{"value": 10.0}]}, {"overlaps": [], "near": []},
                            {"values": [{"value": 11.0}]}, {"near": [{"a": "x", "b": "y", "distance_mm": 2.0}]}]}
        self.assertEqual(sweep.bracket_fresh(data, 1, plan), ref.bracket_fresh(data, 1, plan))
        self.assertEqual(sweep.bracket_key("a", ("x", "y"), -72.5), ref.bracket_key("a", ("x", "y"), -72.5))


REPORT = """# Stage clearance sweep

Generated by `check` with solidcraft-cli 0.53.0 on a made-up machine (3 bodies from 1 part). 12 poses, %d commands; the run took %d s (model build 1.0 s, sweep %d.0 s).

| grid | fixed | varied | poses | sweep s |
|---|---|---|---|---|
| home | - | - | 1 | %d.0 |

- Result cache: %s.
%s"""


class Reports(unittest.TestCase):
    def test_untimed_and_differences_match(self):
        a = REPORT % (40, 9, 8, 3, "not used", "")
        b = REPORT % (12, 2, 1, 1, "3 of 3 calls reused whole", sweep.stamp("cached", "0123456789abcdef") + "\n")
        self.assertEqual(sweep.untimed(a), ref.untimed(a))
        self.assertEqual(sweep.differences(a, b), [])
        self.assertEqual(sweep.differences(a, a.replace("3 bodies", "4 bodies")),
                         ref.differences(a, a.replace("3 bodies", "4 bodies")))
        with self.assertRaises(ValueError):
            sweep.untimed("no report here")


class Tiers(unittest.TestCase):
    def test_a_stamp_reads_back(self):
        h = sweep.model_hash({"b": "2", "a": "1"})
        self.assertEqual(h, sweep.model_hash({"a": "1", "b": "2"}))
        self.assertNotEqual(h, sweep.model_hash({"a": "1", "b": "3"}))
        text = "# r\n\n" + sweep.stamp("full", h) + "\n"
        self.assertEqual(sweep.read_stamp(text), ("full", h))
        self.assertIsNone(sweep.read_stamp("# r\n"))
        with self.assertRaises(ValueError):
            sweep.stamp("fast", h)


if __name__ == "__main__":
    unittest.main()
