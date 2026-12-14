"""S0: plumbing checks. :class:`HoldPose16` answers the measured state 16 times (the robot holds still);
:class:`SlowFirst` also sleeps ``first_delay_s`` (flag, default 45) before its first answer only."""
from __future__ import annotations

import time

from dexbench_policy_server.example import HoldPose

from policy.flags import flags


class HoldPose16(HoldPose):
    def load(self, checkpoint, options):
        super().load(checkpoint, {"action_horizon": "16", **options})


class SlowFirst(HoldPose16):
    def load(self, checkpoint, options):
        super().load(checkpoint, options)
        self.delay_s = float(flags().get("first_delay_s", 45))
        self.waited = False

    def predict(self, images, state, prompt):
        if not self.waited:
            time.sleep(self.delay_s)
            self.waited = True
        return super().predict(images, state, prompt)
