"""SolidCraft CAD tools shared by the jig products that model in SolidCraft (pack-solidcraft).

    from solidcraft_pack import cli, stable, interference, release, sweep

- cli: find the pinned solidcraft-cli, check its version, run a script to exports and a saved design, snapshot,
  eval. Every call meshes on the CPU, so hal (GPU) and a runner without one write the same bytes.
- stable: make a saved .solidcraft design the same bytes for the same script.
- release: the solidcraft-cli version the pack pins, its digest, and install().
- interference: read an inspect.interference result and say why it does not pass.
- sweep: drive a model's joints through a pose grid and check clearance at each pose, in quick, cached and full tiers.
"""
__version__ = "0.4.2"
