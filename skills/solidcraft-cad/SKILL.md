---
name: solidcraft-cad
description: Build, save and check SolidCraft CAD models the way every jig product does - a pinned solidcraft-cli, CPU meshing, byte-stable saved designs and an interference check that a count of 0 alone never passes. Use when writing or changing a generator that runs solidcraft-cli, committing a .solidcraft design, or reading an interference result.
---

# SolidCraft CAD (pack-solidcraft)

This pack is pinned by the product (`[packs] solidcraft = "vX.Y.Z"` in `.jig/config.toml`). jig puts its `bin/` on
your `PATH` and its `python/` on your `PYTHONPATH`. The pack's checkout is read-only: never edit it. If you find a
bug in it, leave a suggestion for the pack (`jig --project pack-solidcraft suggest ...`) and work around it in the
product until a new tag is pinned.

## Rules

1. **The pack pins the CLI.** Every product's committed models are built with the one `solidcraft-cli` version this
   pack names (`solidcraft_pack.release.VERSION`, also `cli.VERSION`), with its release digest. A product takes a new
   CLI by bumping its pack pin; the rebuild in that PR shows whether its models changed. CI installs it with
   `sc-install --github-env` (digest checked; sets `SOLIDCRAFT_CLI` and `SOLIDCRAFT_VERSION`). `cli.check()` refuses
   any other version. On hal a pinned version can sit beside a newer default as `solidcraft-cli-<version>`;
   `$SOLIDCRAFT_CLI` overrides both. Never write the version into a product.
2. **Mesh on the CPU.** Every run through `solidcraft_pack.cli` sets `SOLIDCRAFT_GPU=cpu`. With a GPU (hal) the CLI
   meshed bodies differently from a machine without one, so the same script gave different bytes in CI.
3. **Save through `cli.build`.** It saves the design under its own name in a fresh folder, makes it stable and moves
   it into place: no `.bak` is left and a failed run keeps the old design.
4. **Stable saves drop the cache** (`stable.DROP_CACHE`, the default, Michael 2026-12-08). The cached model holds
   build times and is written or not depending on a background check; without it git holds the design's history,
   and SolidCraft rebuilds the model when the design is opened. `stable.ZERO_TIMINGS` exists only for camdi-lab's
   committed model until it moves; do not choose it for anything new.
5. **A count of 0 is not a pass.** Read an `inspect.interference` result with `sc-check-interference <results.json>
   <what>` (or `solidcraft_pack.interference.problems`): pairs SolidCraft could not work out, pairs past its time
   budget and truncated results all fail.

## Use

```python
from solidcraft_pack import cli, stable, interference

cli.build(cli.VERSION, "model.json", outs=["model.step", "model.3mf"], save="model.solidcraft")
cli.snapshot(cli.VERSION, "renders/iso.png", design="model.solidcraft", view="iso", extra=["--no-grid"])
bodies = cli.evaluate(cli.VERSION, "model.solidcraft")      # eval's JSON text
```

```bash
sc-install --github-env                                       # in a GitHub job: the pack's CLI, digest checked
solidcraft-cli run build.json --results --json-out "$tmp/results.json" --quiet
sc-check-interference "$tmp/results.json" "the closed box"   # exit 1 on any problem
sc-stable-save model.solidcraft                               # a design saved some other way
```

Errors are exceptions (`cli.CliError`, `stable.StableSaveError`); a generator turns them into its own exit.
