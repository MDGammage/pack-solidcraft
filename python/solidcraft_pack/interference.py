"""An inspect.interference result, judged: why it does not pass, one line each ([] when it does).

A count of 0 is not enough. A pair whose overlap SolidCraft could not work out is listed in `unchecked`, not counted;
0.53.0 also stops at a time budget (240 s by default) and lists the pairs it did not reach. `truncated` and
`skipped_pairs` (0.15.0 and later), `budget_exceeded` and `pairs_not_checked` (0.53.0) say the same in numbers. Any of
them fails, and so does a result with no `count`, `checked` or `unchecked`. (From the vacuum furnace's
cad/check-interference.py, PR 57.)
"""
import json

KEYS = ("count", "checked", "unchecked")
INCOMPLETE = ("truncated", "skipped_pairs", "budget_exceeded", "pairs_not_checked")


def problems(check):
    missing = [k for k in KEYS if not isinstance(check, dict) or k not in check]
    if missing:
        return ["not an interference result: no " + ", ".join(missing)]
    out = []
    if check["count"]:
        out.append(f"{check['count']} overlaps:")
        out += [f"  {i['a']} / {i['b']}: {i['volume_mm3']:.1f} mm3" for i in check.get("interferences") or []]
    if check["unchecked"]:
        out.append(f"{len(check['unchecked'])} pairs not checked:")
        out += [f"  {u.get('a')} / {u.get('b')}: {u.get('reason')}" for u in check["unchecked"]]
    for k in INCOMPLETE:
        if check.get(k):
            out.append(f"{k}: {check[k]}")
    return out


def last_result(path):
    """The last command's result in solidcraft-cli run's --results --json-out file (None if there is none)."""
    with open(path, encoding="utf-8") as f:
        res = json.load(f)
    items = res["results"] if isinstance(res, dict) else res
    return items[-1] if items else None


def report(path, what, out=print):
    """Print the summary and any problems; return the exit status (1 when it does not pass)."""
    check = last_result(path)
    bad = problems(check)
    if isinstance(check, dict) and all(k in check for k in KEYS):
        out(f"interference ({what}): {check['count']} overlaps over {check['checked']} bodies, "
            f"{len(check['unchecked'])} pairs not checked")
    else:
        out(f"interference ({what}): no result")
    for line in bad:
        out(f"  {line}")
    return 1 if bad else 0
