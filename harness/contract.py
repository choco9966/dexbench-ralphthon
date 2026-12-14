"""The DexBench policy contract: the 62 joints in the kit's canonical order and the (16, 62) action chunk."""

from __future__ import annotations

import json

import numpy as np
from dexbench_policy_server.example import JOINT_NAMES as _JOINT_NAMES_FILE

JOINT_NAMES: list[str] = json.loads(_JOINT_NAMES_FILE.read_text())
HORIZON = 16
N_JOINTS = len(JOINT_NAMES)
_INDEX = {name: i for i, name in enumerate(JOINT_NAMES)}


def idx(name: str) -> int:
    return _INDEX[name]


def group(prefix: str) -> list[int]:
    return [i for i, name in enumerate(JOINT_NAMES) if name.startswith(prefix)]


def _hand(side: str) -> list[int]:
    return [i for i in group(f"{side}_") if not JOINT_NAMES[i].startswith(f"{side}_arm_")]


LEFT_HAND = _hand("left")
RIGHT_HAND = _hand("right")


def validate_chunk(chunk: np.ndarray) -> None:
    chunk = np.asarray(chunk)
    if chunk.shape != (HORIZON, N_JOINTS):
        raise ValueError(f"action chunk is {chunk.shape}, expected {(HORIZON, N_JOINTS)}")
    if not np.isfinite(chunk).all():
        raise ValueError("action chunk has non-finite values")


def hold(state: np.ndarray) -> np.ndarray:
    return np.tile(np.asarray(state, dtype=np.float64), (HORIZON, 1))
