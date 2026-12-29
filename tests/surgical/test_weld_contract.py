"""What a MuJoCo weld actually does when its relative pose is written at runtime.

This exists because the project spent a day believing the opposite. The suturing
page said MuJoCo's weld relpose "does not behave as its documentation reads when
written at runtime", on the evidence of a two-body experiment that wrote the
offset into `eq_data[0:3]` and saw the free body stay 0.95 m away instead of
50 mm. It stayed 0.95 m because `eq_data[0:3]` is not the weld's relative
position: the relative position lives at `[3:6]` and the quaternion at `[6:10]`,
in `w x y z` order. Written there, the weld holds and follows.

These are assertions about the physics engine, not about the surgical task. They
are here so that the next person does not re-derive them, and so that a MuJoCo
upgrade that changes the layout fails a test instead of silently invalidating the
grasp.
"""

from __future__ import annotations

import unittest

try:
    import mujoco
except Exception:  # pragma: no cover - mujoco is the optional sim extra
    mujoco = None

if mujoco is not None:
    import numpy as np

SCENE = """
<mujoco><option timestep="0.002" gravity="0 0 -9.81"/><worldbody>
<body name="tool" pos="0 0 0" mocap="true"><site name="tool_s" pos="0 0 0"/></body>
<body name="free1" pos="0.05 0 0"><freejoint/>
  <geom type="capsule" size="0.001" fromto="0 0 0 0.012 0 0" mass="0.0012"/>
  <site name="free_s" pos="0 0 0"/></body>
</worldbody><equality><weld name="grasp" body1="tool" body2="free1" solref="0.02 1" active="false"/></equality>
</mujoco>
"""


@unittest.skipIf(mujoco is None, "mujoco is not installed; the weld contract is a physics test")
class WeldContractTests(unittest.TestCase):
    def scene(self, tool_at="0 0 0", free_at="0.05 0 0", relpose=None):
        xml = SCENE.replace('pos="0 0 0" mocap="true"', f'pos="{tool_at}" mocap="true"')
        xml = xml.replace('pos="0.05 0 0"', f'pos="{free_at}"', 1)
        if relpose is not None:
            xml = xml.replace('solref="0.02 1" active="false"',
                              f'solref="0.02 1" relpose="{relpose}" active="false"')
        return mujoco.MjModel.from_xml_string(xml), mujoco.MjData(mujoco.MjModel.from_xml_string(xml))

    def test_the_compiled_relative_pose_lives_at_3_6_and_the_quaternion_at_6_10(self):
        model = mujoco.MjModel.from_xml_string(
            SCENE.replace('solref="0.02 1" active="false"',
                          'solref="0.02 1" relpose="0.05 0 0 1 0 0 0" active="false"'))
        row = model.eq_data[0]
        np.testing.assert_allclose(row[0:3], [0.0, 0.0, 0.0], atol=1e-12)
        np.testing.assert_allclose(row[3:6], [0.05, 0.0, 0.0], atol=1e-12)
        np.testing.assert_allclose(row[6:10], [1.0, 0.0, 0.0, 0.0], atol=1e-12)

    def test_a_weld_written_at_runtime_holds_the_body_at_the_offset(self):
        model = mujoco.MjModel.from_xml_string(SCENE.replace('pos="0.05 0 0"', 'pos="1.0 0 0"'))
        data = mujoco.MjData(model)
        mujoco.mj_forward(model, data)
        equality = model.eq("grasp").id
        model.eq_data[equality][3:6] = (0.05, 0.0, 0.0)
        model.eq_data[equality][6:10] = (1.0, 0.0, 0.0, 0.0)  # w, x, y, z
        data.eq_active[equality] = 1
        for _ in range(2000):
            mujoco.mj_step(model, data)
        rel = data.site("free_s").xpos - data.site("tool_s").xpos
        self.assertAlmostEqual(float(np.linalg.norm(rel - np.array([0.05, 0.0, 0.0]))), 0.0, places=3)

    def test_the_welded_body_follows_a_rotation_of_the_tool(self):
        model = mujoco.MjModel.from_xml_string(SCENE)
        data = mujoco.MjData(model)
        mujoco.mj_forward(model, data)
        equality = model.eq("grasp").id
        model.eq_data[equality][3:6] = (0.05, 0.0, 0.0)
        model.eq_data[equality][6:10] = (1.0, 0.0, 0.0, 0.0)
        data.eq_active[equality] = 1
        for _ in range(500):
            mujoco.mj_step(model, data)
        angle = np.pi / 2
        data.mocap_quat[0] = (np.cos(angle / 2), 0.0, 0.0, np.sin(angle / 2))
        data.mocap_pos[0] = (0.0, 0.0, 0.010)
        for _ in range(500):
            mujoco.mj_step(model, data)
        rel = data.site("free_s").xpos - data.site("tool_s").xpos
        # the 50 mm offset is now along the tool's rotated x axis, which is world +y
        np.testing.assert_allclose(rel, [0.0, 0.05, 0.0], atol=2e-3)

    def test_writing_the_offset_into_0_3_moves_the_pair_by_the_offset_instead(self):
        """The mistake the project made, kept as a test so it is not repeated.

        With the body 1.0 m away and 0.05 written into the anchor slot, the pair
        settles at 0.95 m: the anchor moves, the relative pose does not. That is
        the 0.95 m the suturing page reported as the engine misbehaving.
        """
        model = mujoco.MjModel.from_xml_string(
            SCENE.replace('pos="0.05 0 0"', 'pos="1.0 0 0"').replace('gravity="0 0 -9.81"', 'gravity="0 0 0"'))
        data = mujoco.MjData(model)
        mujoco.mj_forward(model, data)
        equality = model.eq("grasp").id
        model.eq_data[equality][0:3] = (0.05, 0.0, 0.0)
        data.eq_active[equality] = 1
        for _ in range(2000):
            mujoco.mj_step(model, data)
        rel = data.site("free_s").xpos - data.site("tool_s").xpos
        self.assertAlmostEqual(float(rel[0]), 0.95, places=3)


if __name__ == "__main__":
    unittest.main()
