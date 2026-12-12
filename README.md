# pack-solidcraft

A jig pack (framework, packs and products design, D1 and D5): the SolidCraft CAD tools the products share, with the
skill that says how to use them and the tests that hold them.

- `python/solidcraft_pack/`: `release` (the solidcraft-cli version every product builds with, its digest, and
  `install`), `cli` (the pinned solidcraft-cli, CPU meshing, build with a stable save, snapshot, eval), `stable`
  (byte-stable saved designs), `interference` (an interference result judged), `sweep` (a clearance sweep over a
  model's joints: pose grids, reach pruning, parallel runs, a result cache by body hash, report compare, tiers).
- `bin/`: `sc-install` (the pinned CLI into a folder; `--github-env` in a job), `sc-check-interference`,
  `sc-stable-save`.
- `skills/solidcraft-cad/SKILL.md`: the rules, for the seats.
- `tests/`: `python3 -m unittest discover -s tests -t .`. `tests/reference/` holds verbatim copies of the code this
  pack replaced, and `stable_save` is held to them byte for byte.

Where it came from: `stable_save` and the CLI runner from MCS's `cad/3d/sclib.py` and camdi-lab's
`model/gen_model.py`, the interference check from the vacuum furnace's `cad/check-interference.py`, the sweep engine from MCS's
`cad/3d/check_clearance.py`. Each product
moves to the pack by a PR that pins a tag and shows its committed files unchanged.

**Taking a new SolidCraft.** Change `release.VERSION` and `release.SHA256` here, fix whatever the new CLI breaks in
the pack, and tag it. Each product then bumps its pin in one PR; its CI installs the new CLI from the pack and
rebuilds its models, so that PR shows exactly what changed. No product names a CLI version of its own.

A product pins it in `.jig/config.toml`:

```toml
[packs]
solidcraft = "v0.4.2"
```

Versions are tags `vX.Y.Z`. A tag is never moved.
