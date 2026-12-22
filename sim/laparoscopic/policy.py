"""A small NumPy policy network, so training needs no deep-learning framework.

The network maps the 11-number observation to the 4-number tip/jaw command.
Two hidden layers of 64 units are enough for this task and train in seconds on
a CPU.
"""

from __future__ import annotations

import numpy as np

OBS_STATE_DIM = 11  # the environment numbers the instrument can sense
ACT_DIM = 4
OBS_DIM = OBS_STATE_DIM + ACT_DIM  # legacy: state plus the previous action
HIDDEN = 64


def init_params(rng: np.random.Generator, hidden: int = HIDDEN,
                obs_dim: int = OBS_DIM) -> dict:
    def he(fan_in: int, fan_out: int) -> np.ndarray:
        return rng.normal(0.0, np.sqrt(2.0 / fan_in), size=(fan_in, fan_out))

    return {
        "w1": he(obs_dim, hidden), "b1": np.zeros(hidden),
        "w2": he(hidden, hidden), "b2": np.zeros(hidden),
        "w3": he(hidden, ACT_DIM), "b3": np.zeros(ACT_DIM),
    }


def forward(params: dict, obs: np.ndarray) -> np.ndarray:
    """Forward pass for a batch of observations, shape (n, obs_dim)."""
    h1 = np.tanh(obs @ params["w1"] + params["b1"])
    h2 = np.tanh(h1 @ params["w2"] + params["b2"])
    return np.tanh(h2 @ params["w3"] + params["b3"])


def act(params: dict, obs: np.ndarray) -> np.ndarray:
    """Single-observation action, clipped to the valid command range.

    The observation must already include the previous action (see augment).
    """
    out = forward(params, np.asarray(obs, dtype=float).reshape(1, -1))[0]
    return np.clip(out, -1.0, 1.0)


def augment(obs: np.ndarray, prev_action: np.ndarray) -> np.ndarray:
    """Append the previous action, so the policy can tell phases apart.

    The scripted expert is a phase machine and the raw 11-number observation
    does not say which phase it is in. The previous command does, and it is a
    normal proprioceptive signal on a real instrument.

    This is the legacy input. It is kept because the committed
    ``artifacts/policy_bc.npz`` was trained on it, but training on it is what
    made the policy unreproducible: at run time the previous action is the
    policy's own smooth output, not the expert's saturated one, so the phase
    signal the network learned to read is not there. See
    docs/LAPAROSCOPIC_SIM.md.
    """
    return np.concatenate([np.asarray(obs, dtype=float),
                           np.asarray(prev_action, dtype=float)])


def features(obs: np.ndarray, prev_action: np.ndarray | None = None,
             use_prev: bool = True) -> np.ndarray:
    """The input vector for one observation, in the layout the weights expect."""
    if use_prev:
        return augment(obs, np.zeros(ACT_DIM) if prev_action is None else prev_action)
    return np.asarray(obs, dtype=float)


class RunningNorm:
    """Observation normaliser, saved with the weights."""

    def __init__(self, mean: np.ndarray | None = None, std: np.ndarray | None = None,
                 dim: int = OBS_DIM):
        self.mean = np.zeros(dim) if mean is None else mean
        self.std = np.ones(dim) if std is None else std

    def fit(self, obs: np.ndarray) -> None:
        self.mean = obs.mean(axis=0)
        self.std = obs.std(axis=0) + 1e-6

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        return (obs - self.mean) / self.std


def save(path: str, params: dict, norm: RunningNorm, extra: dict | None = None) -> None:
    arrays = {f"p_{k}": v for k, v in params.items()}
    arrays["norm_mean"] = norm.mean
    arrays["norm_std"] = norm.std
    if extra:
        for k, v in extra.items():
            arrays[f"meta_{k}"] = np.asarray(v)
    np.savez_compressed(path, **arrays)


def load(path: str) -> tuple[dict, RunningNorm, dict]:
    data = np.load(path, allow_pickle=False)
    params = {k[2:]: data[k] for k in data.files if k.startswith("p_")}
    norm = RunningNorm(data["norm_mean"], data["norm_std"])
    extra = {k[5:]: data[k] for k in data.files if k.startswith("meta_")}
    if "use_prev" in extra:
        extra["use_prev"] = bool(extra["use_prev"])
    else:
        # Weights saved before the feature layout was recorded: the only layout
        # that existed then was the state plus the previous action.
        extra["use_prev"] = int(params["w1"].shape[0]) == OBS_DIM
    return params, norm, extra
