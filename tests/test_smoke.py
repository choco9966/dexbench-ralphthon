def test_kit_importable():
    from dexbench_policy_server import ServedPolicy
    from dexbench_policy_server.example import HoldPose

    assert issubclass(HoldPose, ServedPolicy)
