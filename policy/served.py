"""Run a kit :class:`~dexbench_policy_server.ServedPolicy` in the benchmark's own process (path A): the transport
the benchmark's remote client calls, answered by a local call instead of HTTP. No Isaac imports here (host-testable);
the policy class that plugs it into Arena is :mod:`policy.inproc`."""
from __future__ import annotations

import importlib

import numpy as np


def load_served(ref: str):
    """``"module:Class"`` → an instance, loaded with no checkpoint and no options (like the kit server)."""
    module, _, name = ref.partition(":")
    if not module or not name:
        raise ValueError(f"policy must be 'module:Class', got {ref!r}")
    served = getattr(importlib.import_module(module), name)()
    served.load(None, {})
    return served


class InprocTransport:
    """``info``/``infer``/``reset``/``close`` as ``dexbench_arena.policy.remote_joint_policy.Transport``. A request
    is the codec's ``{"images": {key: (H, W, 3) uint8}, "state": [...], "prompt": str}``; ``reset`` reaches the
    policy's own ``reset()`` when it has one (episode boundary, path A only)."""

    def __init__(self, served):
        self.served = served

    def info(self):
        return self.served.info()

    def infer(self, request, env_ids):
        state = np.asarray(request["state"], dtype=np.float64)
        return {"action": np.asarray(self.served.predict(request["images"], state, request["prompt"]))}

    def reset(self, env_ids=None) -> None:
        reset = getattr(self.served, "reset", None)
        if callable(reset):
            reset()

    def close(self) -> None:
        pass
