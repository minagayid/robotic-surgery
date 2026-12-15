# Dependencies

Four install paths, in the order most people need them.

| Path | Command | What it is for | Installed by CI |
|---|---|---|---|
| Core | `pip install -e .` | The simulator, safety gates, mechanics helper and CLI. Needs NumPy and PyYAML only. | yes |
| Dev | `pip install -e ".[dev]"` | Core plus pytest and ruff. | yes |
| Sim | `pip install -r requirements-sim.txt` | MuJoCo, used only by `examples/mujoco_two_link_demo.py`. | no |
| ML | `pip install -r requirements-ml.txt` | torch, opencv, mediapipe, transformers. Kept for future model backends. | no |

## Why the ML set is not in the default install

The package does not import torch, opencv, mediapipe or transformers anywhere. The learning pipeline is mock-first: `python -m robotic_surgery learning run` works on the core install and returns synthetic frames and mock references. Installing the ML set adds several gigabytes for code that is not called, so it stays optional until a real backend lands.

## Why MuJoCo is listed separately

`examples/mujoco_two_link_demo.py` imports mujoco inside the script. Without it the example fails with an ImportError that the README does not explain. `requirements-sim.txt` and the `sim` extra in `pyproject.toml` close that gap.

## Quick check

```sh
python -m pip install -e ".[dev]"
python -m pytest -q
python -m robotic_surgery demo --json
python -m robotic_surgery learning run --limit 2
```
