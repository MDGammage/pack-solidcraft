# pack-solidcraft

A jig pack (framework, packs and products design, D1 and D5): the SolidCraft CAD tools the products share, with the
skill that says how to use them and the tests that hold them.

- `python/solidcraft_pack/`: `cli` (the pinned solidcraft-cli, CPU meshing, build with a stable save, snapshot,
  eval), `stable` (byte-stable saved designs), `interference` (an interference result judged).
- `bin/`: `sc-check-interference`, `sc-stable-save`.
- `skills/solidcraft-cad/SKILL.md`: the rules, for the seats.
- `tests/`: `python3 -m unittest discover -s tests -t .`. `tests/reference/` holds verbatim copies of the code this
  pack replaced, and `stable_save` is held to them byte for byte.

Where it came from: `stable_save` and the CLI runner from MCS's `cad/3d/sclib.py` and camdi-lab's
`model/gen_model.py`, the interference check from the vacuum furnace's `cad/check-interference.py`. Each product
moves to the pack by a PR that pins a tag and shows its committed files unchanged.

A product pins it in `.jig/config.toml`:

```toml
[packs]
solidcraft = "v0.1.0"
```

Versions are tags `vX.Y.Z`. A tag is never moved.
