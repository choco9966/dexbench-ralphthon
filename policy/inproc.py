"""Path A: the benchmark's ``--model-entry`` policy type ``policy.inproc.InprocPolicy`` with ``served`` set to our
``"module:Class"``. It is the HTTP client (``Cosmos3JointPolicy``: same codec, cameras, joint mapping and action
chunking) with the HTTP call replaced by :class:`policy.served.InprocTransport` and the PNG step skipped.
Importable only inside the DexBench container (Isaac Lab Arena); checked on site by gate G3."""
from __future__ import annotations

from dataclasses import dataclass

from dexbench_arena.policy.remote_joint_policy import RemoteJointPolicy
from dexbench_arena_cosmos.policy import cosmos3_joint_policy as cosmos
from isaaclab_arena.assets.register import register_policy
from isaaclab_arena.policy.policy_base import PolicyBase

from policy.served import InprocTransport, load_served


@dataclass
class InprocPolicyCfg(cosmos.Cosmos3JointPolicyCfg):
    served: str = "policy.s0:HoldPose16"


class _RawCodec(cosmos.Cosmos3Codec):
    def _png(self, frames, name):  # the resized frame itself, not a base64 PNG
        return cosmos.resize_rgb_frames(frames[None], *self.frame_hw)[0]


@register_policy
class InprocPolicy(RemoteJointPolicy, PolicyBase[InprocPolicyCfg]):
    name = "dexbench_ours_inproc"

    def __init__(self, config: InprocPolicyCfg):
        super().__init__(config, InprocTransport(load_served(config.served)), _RawCodec(config),
                         config.action_chunk_length)
