"""Two-instrument suturing in MuJoCo: needle, handover, membrane, thread.

This is the task `docs/MUJOCO_PORT.md` says the port exists for and has not built:
suturing with two instruments and a handover between them. It sits beside
`mj_env.py` and shares its conventions - 240 Hz physics, 50 Hz control, the same
analytic remote-centre-of-motion instrument kinematics, the same kind of honest
note about what is not modelled.

What is simulated:

* **Two instruments**, each a kinematic remote-centre-of-motion tool driven from
  its own trocar, exactly as in `mj_env.py`. The tip is a mocap body, so the
  wrist is a commanded pose rather than a joint chain; the repository has no
  wrist model, and inventing one here would have produced numbers about a
  mechanism that does not exist.
* **A curved needle**, a rigid body built from capsules along an arc of 8 mm
  radius, with two grasp sites: the tail for the first instrument and the middle
  for the second.
* **A grasp that is a real constraint.** Closing a jaw within reach welds the
  needle to that instrument's tip with the relative pose it was grasped at, and
  the weld carries force both ways: the needle pushes the tissue and the tissue
  pushes back through the instrument. This is stricter than the block task,
  which carries its block kinematically.
* **A deformable membrane** (`flexcomp` grid, pinned at its border) that the
  needle has to pierce, with an entry target marked on it.
* **A thread** - a chain of ball-jointed capsule segments hanging from the
  needle's tail - that follows the needle through the puncture.

What is not modelled, and is stated rather than hidden:

* **Tissue is a membrane, not tissue.** A pinned elastic grid has no cut, no
  layer structure, no bleeding, no healing and no suture retention. Puncturing it
  is not a clinical result.
* **No exit and no knot.** The task measures a puncture and a bite depth, not a
  throw with two tissue bites, apposition, or a knot. Those need a tissue model
  with a wound channel and a friction law for thread, which this repository does
  not have.
* **The wrist is commanded, not actuated.** The instrument's orientation is set
  by the controller. Torque limits, cable slack and the wrist's real range of
  motion are not modelled, so no number here is a statement about what a real
  instrument can do.
* **The thread is a chain of capsules with ball joints.** It resists stretching
  through the joint chain, but it has no bending stiffness of its own beyond the
  geometry, no self-collision, and no friction against tissue or against itself.
  Its stretch is measured and reported rather than assumed small.

Nothing here is a clinical claim. It is a simulated needle in a simulated
membrane.
"""

from __future__ import annotations

import math
import time
import os
import sys

import mujoco
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.join(os.path.dirname(HERE), "laparoscopic") not in sys.path:
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "laparoscopic"))

from env import SHAFT_TO_TIP, TIP_MAX, TIP_MIN, TROCAR_HEIGHT, YAW_LIMIT, PITCH_LIMIT  # noqa: E402

CONTROL_HZ = 50
SIM_HZ = 240
SUBSTEPS = SIM_HZ // CONTROL_HZ
MAX_STEPS = 400

MEMBRANE_Z = 0.030
# The trocars sit behind the work area in +x, because the instrument reaches
# forward along -x: a trocar placed above the work area cannot reach it without
# a yaw beyond the cone limit.
TROCAR_A = np.array([0.030, -0.050, 0.300])
TROCAR_B = np.array([0.030, 0.050, 0.300])

NEEDLE_RADIUS = 0.008
NEEDLE_SWEEP_DEG = 90.0
NEEDLE_SEGMENTS = 7
NEEDLE_MASS = 0.0012
NEEDLE_CENTRE = np.array([-0.030, -0.045, 0.0360])  # resting on the needle pad
# Arc centre for the puncture. Lowered 1 mm on 29 Dec, when the thread was moved
# onto the needle's tail where it belongs: eighteen 0.08 g links hang from that
# tail, more mass than the needle itself, and the needle rides lower because of
# them. At 0.0360 with the thread actually attached the bite bottomed out at
# 1.15 mm and no episode completed; at 0.0350 it is 2.15 mm with a 0.35 mm entry
# error, both better than the 1.85 mm and 0.94 mm measured with a thread that was
# 65 mm away from the eye and riding along as a passenger.
DRIVE_CENTRE = np.array([-0.030, 0.0, 0.0350])
HANDOVER_CENTRE = np.array([-0.030, 0.0, 0.0580])
NEEDLE_REST_TOP = 0.0298
GRASP_RADIUS = 0.004

# Collision bitmasks: the thread collides with the membrane and the needle, and
# not with itself, so a chain of capsules does not fight its own contacts.
NEEDLE_BIT = 1
THREAD_BIT = 2
MEMBRANE_BIT = 4

# The wound channel: the region of membrane the needle opened, through which the
# thread is allowed to pass. Without it a thread with collisions on can only lie
# on top of the membrane, because the membrane has no cut in it.
# How far the needle pushes the membrane down before it tears through.
TEAR_DEPTH = 0.0020

WOUND_CHANNEL_RADIUS = 0.0030
WOUND_CHANNEL_DEPTH = 0.0080

# Link mass. Eighteen links at 0.08 g make the chain 1.44 g, heavier than the
# 1.2 g needle it hangs from. Measured on 29 Dec: dropping the links to 0.02 g
# (a 4-0 suture is about 4 mg per 4 mm) did not make the task better, it made the
# kinematic expert stop completing altogether - bite 0.5 mm on every seed - so the
# mass stays where the task was tuned, and the weight is recorded as a known
# steering force on the kinematic path rather than treated as negligible. It is
# not the reason the weld path fails: that is the dynamic tip's missing rotation
# (d0ac617), with the weld relpose itself corrected in 457b32f.
THREAD_LINK_MASS = 0.00008
THREAD_SEGMENTS = 18
THREAD_SEGMENT = 0.004
THREAD_RADIUS = 0.0004

ACTION_XY = 0.0020
ACTION_Z = 0.0020
ACTION_ROLL = 0.05  # radians per control step
JAW_RATE = 0.25


def joints_to_tip_at(trocar: np.ndarray, yaw: float, pitch: float, insertion: float) -> np.ndarray:
    """Tip position for an instrument whose remote centre is ``trocar``."""
    return np.array(
        [
            trocar[0] - math.sin(pitch) * math.cos(yaw) * insertion,
            trocar[1] - math.sin(pitch) * math.sin(yaw) * insertion,
            trocar[2] - math.cos(pitch) * insertion,
        ]
    )


def cone_clamp_at(trocar: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Clamp a tip target into the cone an instrument at ``trocar`` can reach."""
    rel = np.asarray(target, dtype=float) - trocar
    distance = float(np.linalg.norm(rel))
    if distance < 1e-9:
        return trocar - np.array([0.0, 0.0, TIP_MIN])
    unit = rel / distance
    polar = min(math.acos(float(np.clip(-unit[2], -1.0, 1.0))), PITCH_LIMIT)
    horizontal = math.hypot(unit[0], unit[1])
    azimuth = 0.0 if horizontal < 1e-12 else math.atan2(-unit[1], -unit[0])
    azimuth = float(np.clip(azimuth, -YAW_LIMIT, YAW_LIMIT))
    distance = float(np.clip(distance, TIP_MIN, TIP_MAX))
    return joints_to_tip_at(trocar, azimuth, polar, distance)


def _needle_points() -> list[tuple[float, float, float]]:
    half = math.radians(NEEDLE_SWEEP_DEG) / 2.0
    angles = np.linspace(-half, half, NEEDLE_SEGMENTS + 1)
    return [(NEEDLE_RADIUS * math.cos(a), 0.0, NEEDLE_RADIUS * math.sin(a)) for a in angles]


def _needle_xml() -> str:
    points = _needle_points()
    capsule = NEEDLE_RADIUS * math.sin(math.radians(NEEDLE_SWEEP_DEG) / (2 * NEEDLE_SEGMENTS))
    length = float(np.linalg.norm(np.subtract(points[1], points[0])))
    geoms = []
    for start, end in zip(points[:-1], points[1:]):
        mid = np.add(start, end) / 2.0
        direction = np.subtract(end, start)
        angle = math.atan2(direction[2], direction[0])
        geoms.append(
            f'<geom type="capsule" size="0.0004 {length / 2:.6f}" '
            f'pos="{mid[0]:.6f} {mid[1]:.6f} {mid[2]:.6f}" '
            f'euler="0 {-angle:.6f} 0" mass="{NEEDLE_MASS / NEEDLE_SEGMENTS:.8f}" '
            f'rgba="0.75 0.78 0.82 1" friction="0.6 0.005 0.0001" '
            f'contype="{NEEDLE_BIT}" conaffinity="{NEEDLE_BIT | THREAD_BIT | MEMBRANE_BIT}"/>'
        )
    return "\n      ".join(geoms)


def _thread_xml(origin: tuple[float, float, float]) -> str:
    inner = ""
    for index in range(THREAD_SEGMENTS - 1, -1, -1):
        position = (
            f'pos="{origin[0]:.6f} {origin[1]:.6f} {origin[2]:.6f}"'
            if index == 0
            else f'pos="0 0 {-THREAD_SEGMENT:.6f}"'
        )
        inner = (
            f'<body name="thread{index}" {position}>'
            f'<joint type="ball" damping="0.0008" armature="0.00002"/>'
            f'<geom name="threadgeom{index}" type="capsule" '
            f'size="{THREAD_RADIUS} {THREAD_SEGMENT / 2:.6f}" '
            f'pos="0 0 {-THREAD_SEGMENT / 2:.6f}" mass="{THREAD_LINK_MASS}" '
            f'rgba="0.15 0.35 0.85 1" contype="{THREAD_BIT}" '
            f'conaffinity="{NEEDLE_BIT | MEMBRANE_BIT}"/>'
            f"{inner}</body>"
        )
    return inner


def _dynamic_tip_xml(name: str, start: np.ndarray, rgba: str) -> str:
    """A tip body on three slide joints and one roll, driven by position servos.

    A mocap tip is infinitely stiff and massless, which is why a weld to it has
    nowhere to put the grasp force. This tip has mass and its servos are springs:
    the grasp force has a compliance path, and the tip can lag its command, so the
    remote-centre error becomes something to measure rather than a zero.

    The roll joint is the drive's fourth degree of freedom. Without it the tip
    could only translate, so a needle welded to it could be pushed and never
    turned - 13.0 degrees swept against 42.4 on the kinematic path (d0ac617) - and
    a needle that cannot turn cannot be rolled through a membrane.
    """
    return (
        f'\n    <body name="{name}" pos="{start[0]:.4f} {start[1]:.4f} {start[2]:.4f}">'
        f'\n      <joint name="{name}_x" type="slide" axis="1 0 0" damping="0.5"/>'
        f'\n      <joint name="{name}_y" type="slide" axis="0 1 0" damping="0.5"/>'
        f'\n      <joint name="{name}_z" type="slide" axis="0 0 1" damping="0.5"/>'
        f'\n      <joint name="{name}_roll" type="hinge" axis="0 1 0" damping="1.0" armature="0.02"/>'
        f'\n      <geom name="{name}_marker" type="sphere" size="0.0015" mass="0.02" contype="0" conaffinity="0" rgba="{rgba}"/>'
        # The shaft is what makes the roll joint physical: a hinge on a point mass
        # has no rotational inertia to speak of, and a stiff servo on it drove the
        # solver to NaN (QACC at the roll degree of freedom).
        f'\n      <geom name="{name}_shaft" type="capsule" fromto="0 -0.030 0 0 0.006 0" size="0.0015" mass="0.05" contype="0" conaffinity="0" rgba="{rgba}"/>'
        f'\n    </body>'
    )


def expected_element_count(rings: int, segments: int, hole_m: float,
                           outer_m: float) -> int:
    """Elements a correct removal leaves, from a second implementation.

    This does not call the builder and does not read its arrays: it builds its own
    polar lattice from the parameters, removes the elements whose centroid falls
    inside the hole, prunes until every vertex belongs to at least two elements, and
    counts what is left. Two implementations of one specification agreeing is the
    most a reference can honestly claim - it says the compiled model is the membrane
    the specification describes, not that the specification is right.
    """
    vertices = []
    for ring in range(rings + 1):
        radius = outer_m * ring / rings
        for step in range(segments):
            angle = 2.0 * math.pi * step / segments
            vertices.append((radius * math.cos(angle), radius * math.sin(angle)))
    faces = []
    for ring in range(rings):
        for step in range(segments):
            a0 = ring * segments + step
            a1 = ring * segments + (step + 1) % segments
            b0 = (ring + 1) * segments + step
            b1 = (ring + 1) * segments + (step + 1) % segments
            faces.append((a0, a1, b0))
            faces.append((a1, b1, b0))
    kept = []
    for face in faces:
        cx = sum(vertices[index][0] for index in face) / 3.0
        cy = sum(vertices[index][1] for index in face) / 3.0
        if math.hypot(cx, cy) >= hole_m:
            kept.append(face)
    while True:
        counts: dict[int, int] = {}
        for face in kept:
            for index in face:
                counts[index] = counts.get(index, 0) + 1
        thin = {index for index, count in counts.items() if count < 2}
        if not thin:
            break
        pruned = [face for face in kept if not (set(face) & thin)]
        if len(pruned) == len(kept):
            break
        kept = pruned
    return len(kept)


def membrane_connectivity_report(model, data, centre_xy, hole_m: float,
                                 expected: int) -> dict:
    """Read the compiled flex back out of MuJoCo and check its topology.

    A passing displacement check says the membrane moved; it does not say the
    membrane is the one that was intended. This reads what MuJoCo actually holds -
    the elements it compiled, their vertices, and the vertex positions - and checks
    what a vertex count cannot: that the hole is where the needle went, that the
    hole edge is closed, that no vertex is orphaned, that no element is duplicated,
    and that the element count is the one an independent calculation says a correct
    removal leaves.
    """
    centre = np.asarray(centre_xy, dtype=float)[:2]
    positions = np.array(data.flexvert_xpos, dtype=float)
    elements = []
    for flex in range(model.nflex):
        start = model.flex_elemadr[flex]
        count = model.flex_elemnum[flex]
        for element in range(count):
            offset = start + element * 3  # dim 2: three vertices per element
            elements.append(tuple(int(v) for v in model.flex_elem[offset:offset + 3]))
    used = {vertex for element in elements for vertex in element}
    centroids = np.array([positions[list(element)].mean(axis=0) for element in elements])
    radius = np.linalg.norm(centroids[:, :2] - centre, axis=1)
    vertex_radius = np.linalg.norm(positions[:, :2] - centre, axis=1)
    positive = vertex_radius[vertex_radius > 1e-6]
    spacing = float(positive.min()) if positive.size else 0.0
    # Adjacency straight out of the compiled elements.
    adjacency: dict[int, set[int]] = {index: set() for index in range(len(positions))}
    for element in elements:
        for a, b in ((element[0], element[1]), (element[1], element[2]), (element[2], element[0])):
            adjacency[a].add(b)
            adjacency[b].add(a)
    # The hole boundary is the set of vertices whose degree is lower than a full
    # lattice site's, and it is closed when those vertices form a single cycle:
    # every one of them has exactly two neighbours that are also on the boundary.
    degree = {index: len(neighbours) for index, neighbours in adjacency.items()}
    full = max(degree.values()) if degree else 0
    boundary = {index for index, value in degree.items() if value < full}
    on_boundary = {index: sum(1 for other in adjacency[index] if other in boundary)
                   for index in boundary}
    closed_cycle = bool(boundary) and all(value == 2 for value in on_boundary.values())
    duplicates = len(elements) - len({tuple(sorted(element)) for element in elements})
    return {
        "vertices": int(model.nflexvert),
        "elements": int(model.nflexelem),
        "expected_elements": int(expected),
        "count_matches": int(model.nflexelem) == int(expected),
        "hole_radius_mm": round(float(radius.min()) * 1000.0, 3),
        "hole_required_mm": round(hole_m * 1000.0, 3),
        "hole_present": bool(radius.min() >= hole_m - 1e-6),
        "orphan_vertices": int(len(positions) - len(used)),
        "duplicate_elements": int(duplicates),
        "boundary_vertices": int(len(boundary)),
        "boundary_degrees": sorted(set(on_boundary.values())),
        "edge_closed": closed_cycle,
        "passes": bool(radius.min() >= hole_m - 1e-6 and closed_cycle
                       and len(used) == len(positions) and duplicates == 0
                       and int(model.nflexelem) == int(expected)),
    }


def _membrane_xml(centre_xy, z: float, hole_m: float = WOUND_CHANNEL_RADIUS,
                  outer_m: float = 0.012, rings: int = 6, segments: int = 24):
    """A sheet with a hole, made by removing elements rather than by building a ring.

    An annulus built from rings has a free inner edge with nothing behind it, and
    anything lying on that edge tows it. Removing the elements inside the hole from
    a full sheet leaves the hole edge attached to the lattice on every side it has,
    so the edge is held by the same constraints as the rest of the tissue.

    The outer ring is assigned to the world body, which is how a flex vertex is
    pinned; the rest belong to one light body on three slides, the shape `flexcomp`
    generates for a deformable sheet. `<elasticity/>` plus a top-level `<flex>`
    equality is what `flexcomp` compiles `<edge equality="true"/>` into.
    """
    verts, faces = [], []
    for ring in range(rings + 1):
        radius = outer_m * ring / rings
        for step in range(segments):
            angle = 2.0 * math.pi * step / segments
            verts.append((centre_xy[0] + radius * math.cos(angle),
                          centre_xy[1] + radius * math.sin(angle), z))
    for ring in range(rings):
        for step in range(segments):
            a0 = ring * segments + step
            a1 = ring * segments + (step + 1) % segments
            b0 = (ring + 1) * segments + step
            b1 = (ring + 1) * segments + (step + 1) % segments
            faces += [(a0, a1, b0), (a1, b1, b0)]
    centre = np.asarray(centre_xy, dtype=float)[:2]
    kept = [face for face in faces
            if float(np.linalg.norm(sum(np.array(verts[i][:2]) for i in face) / 3.0 - centre)) >= hole_m]
    # Removing by centroid can leave a vertex attached by a single element - a flap
    # rather than an edge. Prune those too, repeatedly, until every surviving vertex
    # belongs to at least two elements: the hole boundary is then a closed cycle and
    # the sheet has no one-element tabs hanging off it.
    while True:
        counts: dict[int, int] = {}
        for face in kept:
            for index in face:
                counts[index] = counts.get(index, 0) + 1
        thin = {index for index, count in counts.items() if count < 2}
        if not thin:
            break
        pruned = [face for face in kept if not (set(face) & thin)]
        if len(pruned) == len(kept):
            break
        kept = pruned
    used = sorted({index for face in kept for index in face})
    remap = {old: new for new, old in enumerate(used)}
    verts = [verts[index] for index in used]
    faces = [[remap[index] for index in face] for face in kept]
    pinned = {remap[index] for index in used if index >= rings * segments}
    bodies = " ".join("world" if index in pinned else "tissue_panel"
                      for index in range(len(verts)))
    body_xml = (
        '\n    <body name="tissue_panel" pos="0 0 0">'
        '\n      <inertial pos="0 0 0" mass="0.0024" diaginertia="4e-08 4e-08 4e-08"/>'
        '\n      <joint type="slide" axis="1 0 0"/>'
        '\n      <joint type="slide" axis="0 1 0"/>'
        '\n      <joint type="slide" axis="0 0 1"/>'
        '\n    </body>'
    )
    flex_xml = (
        '\n  <deformable>'
        f'\n    <flex name="tissue" radius="0.0004" body="{bodies}"'
        f'\n          vertex="{" ".join("%.6f %.6f %.6f" % vertex for vertex in verts)}"'
        f'\n          element="{" ".join(str(index) for face in faces for index in face)}">'
        '\n      <elasticity/>'
        '\n    </flex>'
        '\n  </deformable>'
    )
    return body_xml, flex_xml


def build_xml(*, thread: bool = True, tissue: bool = True, needle_centre: np.ndarray | None = None,
              dynamic_tips: bool = False, hole_at: np.ndarray | None = None) -> str:
    """The scene, generated so the thread length and needle shape stay parameters."""
    centre = NEEDLE_CENTRE if needle_centre is None else np.asarray(needle_centre, dtype=float)
    tail = (NEEDLE_RADIUS * math.cos(math.radians(-NEEDLE_SWEEP_DEG / 2)) + centre[0],
            centre[1],
            NEEDLE_RADIUS * math.sin(math.radians(-NEEDLE_SWEEP_DEG / 2)) + centre[2])
    tissue_xml = ""
    deformable_xml = ""
    tissue_equality = ""
    if tissue and hole_at is not None:
        tissue_xml, deformable_xml = _membrane_xml(
            np.asarray(hole_at, dtype=float)[:2], MEMBRANE_Z)
        tissue_equality = '\n    <flex flex="tissue"/>'
    elif tissue:
        tissue_xml = f'''
    <flexcomp name="tissue" type="grid" dim="2" count="5 5 1" spacing="0.006 0.006 0.004"
              pos="{ENTRY_TARGET_XY[0] - 0.012:.4f} {ENTRY_TARGET_XY[1] - 0.012:.4f} {MEMBRANE_Z:.4f}"
              radius="0.0004" mass="0.003" rgba="0.82 0.45 0.45 1">
      <!-- Edge constraints, not material elasticity. A flex with `young` and no
           edge constraints has no coupling between its vertices in this MuJoCo
           build: the pinned border stays and the interior free-falls onto the
           floor, which is what this membrane did until it was measured. MuJoCo
           refuses both at once ("flex constraints and elasticity (young) cannot
           both be present"), so the membrane is an inextensible pinned sheet:
           it holds, it bends, it does not stretch. -->
      <edge equality="true"/>
      <pin id="0 1 2 3 4 5 9 10 14 15 19 20 24"/>
    </flexcomp>'''
    # The chain hangs inside the needle body, so its first link takes a pose in the
    # needle's own frame. It used to be given the tail's world position, which the
    # needle body then added its own position to again: the thread sat 65 mm from
    # the eye it was supposed to hang from, floated above the tray, and followed the
    # needle as a passenger rather than a thread through the wound.
    thread_xml = _thread_xml(tuple(np.subtract(tail, centre))) if thread else ""

    if dynamic_tips:
        start_a = joints_to_tip_at(TROCAR_A, 0.0, 0.55, 0.24)
        start_b = joints_to_tip_at(TROCAR_B, 0.0, 0.55, 0.24)
        tips_xml = _dynamic_tip_xml("tipA", start_a, "0.85 0.20 0.20 1") + _dynamic_tip_xml("tipB", start_b, "0.20 0.35 0.85 1")
        actuators = (
            '\n  <actuator>'
            '\n    <position name="servoA_x" joint="tipA_x" kp="30000" kv="200"/>'
            '\n    <position name="servoA_y" joint="tipA_y" kp="30000" kv="200"/>'
            '\n    <position name="servoA_z" joint="tipA_z" kp="30000" kv="200"/>'
            '\n    <position name="servoB_x" joint="tipB_x" kp="30000" kv="200"/>'
            '\n    <position name="servoB_y" joint="tipB_y" kp="30000" kv="200"/>'
            '\n    <position name="servoB_z" joint="tipB_z" kp="30000" kv="200"/>'
            '\n    <position name="servoA_roll" joint="tipA_roll" kp="50" kv="4"/>'
            '\n    <position name="servoB_roll" joint="tipB_roll" kp="50" kv="4"/>'
            '\n  </actuator>'
        )
    else:
        tips_xml = (
            f'\n    <body name="tipA" mocap="true" pos="{TROCAR_A[0]:.4f} {TROCAR_A[1]:.4f} 0.15">'
            f'\n      <geom name="tipA_marker" type="sphere" size="0.0015" contype="0" conaffinity="0" rgba="0.85 0.20 0.20 1"/>'
            f'\n    </body>'
            f'\n    <body name="tipB" mocap="true" pos="{TROCAR_B[0]:.4f} {TROCAR_B[1]:.4f} 0.15">'
            f'\n      <geom name="tipB_marker" type="sphere" size="0.0015" contype="0" conaffinity="0" rgba="0.20 0.35 0.85 1"/>'
            f'\n    </body>'
        )
        actuators = ""
    return f'''<mujoco model="suturing">
  <compiler angle="radian"/>
  <option timestep="{1.0 / SIM_HZ:.9f}" gravity="0 0 -9.81" integrator="implicitfast"/>
  <visual><global offwidth="320" offheight="240"/></visual>
  <worldbody>
    <light pos="0 0 1" dir="0 0 -1" diffuse="0.9 0.9 0.9"/>
    <geom name="floor" type="plane" size="0.3 0.3 0.01" pos="0 0 0"
          friction="1.0 0.005 0.0001" rgba="0.90 0.88 0.84 1"/>
    {tips_xml}
    <geom name="needle_pad" type="box" size="0.008 0.008 {NEEDLE_REST_TOP / 2:.5f}"
          pos="{centre[0]:.4f} {centre[1]:.4f} {NEEDLE_REST_TOP / 2:.5f}"
          friction="1.0 0.005 0.0001" rgba="0.40 0.50 0.60 1"/>
    <body name="tray" pos="{centre[0]:.6f} {centre[1]:.6f} {centre[2]:.6f}"/>
    <body name="needle" pos="{centre[0]:.6f} {centre[1]:.6f} {centre[2]:.6f}">
      <freejoint name="needle_free"/>
      {_needle_xml()}
      {thread_xml}
    </body>{tissue_xml}
  </worldbody>{deformable_xml}
  <equality>
    <!-- The needle rests in a tray until an instrument lifts it. The grasp
         itself is a kinematic carry in the environment, not a constraint: the
         needle's pose is set from the holding instrument each substep, the way
         the block task carries its block. See the module docstring for what
         that does and does not buy. -->
    <weld name="tray_hold" body1="tray" body2="needle" active="true" solref="0.002 1"/>

    <weld name="graspA" body1="tipA" body2="needle" active="false" solref="0.02 1"/>
    <weld name="graspB" body1="tipB" body2="needle" active="false" solref="0.02 1"/>{tissue_equality}
  </equality>{actuators}
</mujoco>
'''


class SutureEnv:
    """Two instruments, one needle, one membrane, one thread."""

    def __init__(self, seed: int = 0, *, thread: bool = True, tissue: bool = True,
                 render: bool = False, width: int = 640, height: int = 480,
                 randomize: bool = True, needle_centre: np.ndarray | None = None,
                 dynamic_tips: bool = False):
        self.dynamic_tips = dynamic_tips
        self.xml = build_xml(thread=thread, tissue=tissue, needle_centre=needle_centre, dynamic_tips=dynamic_tips)
        self.model = mujoco.MjModel.from_xml_string(self.xml)
        self._assign_collision_bits()
        self.model.opt.timestep = 1.0 / SIM_HZ
        self.data = mujoco.MjData(self.model)
        self.render_enabled = render
        self.width, self.height = width, height
        self.randomize = randomize
        self.rng = np.random.default_rng(seed)
        self.has_thread = thread
        self.has_tissue = tissue
        self.needle_qpos = self.model.jnt_qposadr[self.model.joint("needle_free").id]
        self.needle_qvel = self.model.jnt_dofadr[self.model.joint("needle_free").id]
        if not dynamic_tips:
            self.tipA = self.model.body("tipA").mocapid[0]
            self.tipB = self.model.body("tipB").mocapid[0]
        else:
            self.tip_start_a = joints_to_tip_at(TROCAR_A, 0.0, 0.55, 0.24)
            self.tip_start_b = joints_to_tip_at(TROCAR_B, 0.0, 0.55, 0.24)
        self.tray = self.model.equality("tray_hold").id
        self.graspA = self.model.equality("graspA").id
        self.graspB = self.model.equality("graspB").id
        self.needle_body = self.model.body("needle").id
        self.reset()

    # ---------------------------------------------------------------- scene
    def reset(self, needle_xy: tuple[float, float] | None = None) -> np.ndarray:
        mujoco.mj_resetData(self.model, self.data)
        jitter = 0.0015 if self.randomize else 0.0
        offset = np.array([self.rng.uniform(-jitter, jitter), self.rng.uniform(-jitter, jitter), 0.0])
        if needle_xy is not None:
            offset = np.array([needle_xy[0] - NEEDLE_CENTRE[0], needle_xy[1] - NEEDLE_CENTRE[1], 0.0])
        q = self.needle_qpos
        self.data.qpos[q:q + 3] = NEEDLE_CENTRE + offset
        self.data.qpos[q + 3:q + 7] = [1.0, 0.0, 0.0, 0.0]
        self.data.qvel[self.needle_qvel:self.needle_qvel + 6] = 0.0
        # Every ball joint starts at the identity quaternion; a zero quaternion
        # is a malformed model and produces no dynamics at all.
        for joint in range(self.model.njnt):
            if self.model.jnt_type[joint] == mujoco.mjtJoint.mjJNT_BALL:
                address = self.model.jnt_qposadr[joint]
                self.data.qpos[address:address + 4] = [1.0, 0.0, 0.0, 0.0]
        self.tip_a = joints_to_tip_at(TROCAR_A, 0.0, 0.55, 0.24)
        self.tip_b = joints_to_tip_at(TROCAR_B, 0.0, 0.55, 0.24)
        self.roll_a = 0.0
        self.roll_b = 0.0
        self.jaw_a = 1.0
        self.jaw_b = 1.0
        self.held_a = False
        self.held_b = False
        self.grasp_offset: list[np.ndarray | None] = [None, None]
        self.grasp_rotation: list[np.ndarray | None] = [None, None]
        self.steps = 0
        self.max_rcm_error = 0.0
        self.puncture = False
        # The channel opens when the needle crosses the membrane; until then
        # there is nothing for the thread to pass through.
        self.channel: np.ndarray | None = None
        self.channel_segments = 0
        self.entry_xy: np.ndarray | None = None
        self.min_tip_z = 10.0
        self._place_tips()
        self._set_grasp(0, False)
        self._set_grasp(1, False)
        self.data.eq_active[self.tray] = 1  # the needle rests in its tray until an instrument takes it
        mujoco.mj_forward(self.model, self.data)
        for _ in range(60):  # let the needle and thread settle before the task starts
            mujoco.mj_step(self.model, self.data)
        self._place_tips()
        self.start_needle_tip = self.needle_tip()
        # Rest shape of the membrane, taken before anything touches it.
        self.membrane_rest = np.array(self.data.flexvert_xpos, dtype=float).copy() if self.has_tissue else None
        self.membrane_centre = np.array(ENTRY_TARGET_XY, dtype=float)
        # The rebuild replaces the membrane, so a single rest shape cannot span
        # the episode: deformation is tracked as a running maximum, each phase
        # measured against the shape it started from.
        self.max_membrane_deformation_mm = 0.0
        self.max_rim_displacement_mm = 0.0
        self.rebuilds = 0
        self.connectivity = {}
        self.rebuild_seconds = 0.0
        return self.observation()

    def _place_tips(self) -> None:
        if self.dynamic_tips:
            # Position servos: the command is a displacement from each slide
            # joint's zero, so the tip follows with the servo's own lag.
            self.data.ctrl[0:3] = np.asarray(self.tip_a, dtype=float) - self.tip_start_a
            self.data.ctrl[3:6] = np.asarray(self.tip_b, dtype=float) - self.tip_start_b
            # The drive's roll, which the three slides could not carry. The joint
            # starts at zero, so the command is the angle itself.
            self.data.ctrl[6] = self.roll_a
            self.data.ctrl[7] = self.roll_b
            return
        self.data.mocap_pos[self.tipA] = self.tip_a
        self.data.mocap_pos[self.tipB] = self.tip_b
        self.data.mocap_quat[self.tipA] = [math.cos(self.roll_a / 2), 0.0, math.sin(self.roll_a / 2), 0.0]
        self.data.mocap_quat[self.tipB] = [math.cos(self.roll_b / 2), 0.0, math.sin(self.roll_b / 2), 0.0]

    # -------------------------------------------------------------- readouts
    def needle_tip(self) -> np.ndarray:
        """The leading end of the needle, in world coordinates."""
        return np.array(self.data.xpos[self.needle_body]) + np.array(self.data.xmat[self.needle_body]).reshape(3, 3) @ np.array(
            [NEEDLE_RADIUS * math.cos(math.radians(NEEDLE_SWEEP_DEG / 2)), 0.0,
             NEEDLE_RADIUS * math.sin(math.radians(NEEDLE_SWEEP_DEG / 2))]
        )

    def needle_tail(self) -> np.ndarray:
        return np.array(self.data.xpos[self.needle_body]) + np.array(self.data.xmat[self.needle_body]).reshape(3, 3) @ np.array(
            [NEEDLE_RADIUS * math.cos(math.radians(-NEEDLE_SWEEP_DEG / 2)), 0.0,
             NEEDLE_RADIUS * math.sin(math.radians(-NEEDLE_SWEEP_DEG / 2))]
        )

    def grasp_site(self, which: int) -> np.ndarray:
        """Where each instrument should aim: the tail for A, the middle for B."""
        angle = math.radians(-NEEDLE_SWEEP_DEG / 2 + (0.0 if which == 0 else NEEDLE_SWEEP_DEG / 2))
        local = np.array([NEEDLE_RADIUS * math.cos(angle), 0.0, NEEDLE_RADIUS * math.sin(angle)])
        return np.array(self.data.xpos[self.needle_body]) + np.array(self.data.xmat[self.needle_body]).reshape(3, 3) @ local

    def observation(self) -> np.ndarray:
        tip = self.needle_tip()
        return np.concatenate([
            self.tip_a, self.tip_b, tip, tip - self.tip_a, tip - self.tip_b,
            [self.jaw_a, self.jaw_b, float(self.held_a), float(self.held_b)],
        ]).astype(np.float64)

    def _cut_at_puncture(self) -> None:
        """Rebuild the scene with the hole where the needle actually crossed.

        Everything up to this moment met an intact membrane, so the entry error
        stays a measurement of the needle meeting tissue. The needle, the thread,
        the tips and the weld relative poses are carried across; the membrane is
        new, so its vertices start flat and its own rest shape is recaptured.
        """
        start = time.perf_counter()
        old_model, old_data = self.model, self.data
        self.xml = build_xml(thread=self.has_thread, tissue=self.has_tissue,
                             hole_at=np.asarray(self.entry_xy, dtype=float),
                             dynamic_tips=self.dynamic_tips)
        model = mujoco.MjModel.from_xml_string(self.xml)
        data = mujoco.MjData(model)
        model.opt.timestep = 1.0 / SIM_HZ
        # The membrane is appended last, so every joint that existed before keeps
        # its address and the new panel's slides sit at the end.
        # The membrane contributes a different number of joints before and after
        # the cut, so a flat copy of qpos is wrong past it. Joints are matched by
        # the body they belong to and their order within that body, which is the
        # one thing the two models share.
        def joint_key(model, joint):
            body = model.jnt_bodyid[joint]
            name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, body) or ""
            same_body = [j for j in range(model.njnt) if model.jnt_bodyid[j] == body]
            return (name, same_body.index(joint))

        old_map = {joint_key(old_model, j): j for j in range(old_model.njnt)}
        for joint in range(model.njnt):
            key = joint_key(model, joint)
            if key not in old_map:
                continue
            source = old_map[key]
            width_q = {mujoco.mjtJoint.mjJNT_FREE: 7, mujoco.mjtJoint.mjJNT_BALL: 4}.get(
                int(model.jnt_type[joint]), 1)
            width_v = {mujoco.mjtJoint.mjJNT_FREE: 6, mujoco.mjtJoint.mjJNT_BALL: 3}.get(
                int(model.jnt_type[joint]), 1)
            new_q = model.jnt_qposadr[joint]
            old_q = old_model.jnt_qposadr[source]
            data.qpos[new_q:new_q + width_q] = old_data.qpos[old_q:old_q + width_q]
            new_v = model.jnt_dofadr[joint]
            old_v = old_model.jnt_dofadr[source]
            data.qvel[new_v:new_v + width_v] = old_data.qvel[old_v:old_v + width_v]
        data.mocap_pos[:] = old_data.mocap_pos[:]
        data.mocap_quat[:] = old_data.mocap_quat[:]
        for name in ("tray_hold", "graspA", "graspB"):
            old_id = old_model.equality(name).id
            new_id = model.equality(name).id
            model.eq_data[new_id] = old_model.eq_data[old_id]
            data.eq_active[new_id] = old_data.eq_active[old_id]
        # A rebuild that changes nothing looks exactly like a rebuild that worked:
        # the episode runs, the counters move, and the numbers come back the same.
        # The membrane must actually be a different membrane afterwards.
        if self.has_tissue:
            assert model.nflexvert != old_model.nflexvert, (
                "the rebuild did not change the membrane: "
                f"{old_model.nflexvert} vertices before and after")
        self.model, self.data = model, data
        self._assign_collision_bits()
        self.needle_qpos = self.model.jnt_qposadr[self.model.joint("needle_free").id]
        self.needle_qvel = self.model.jnt_dofadr[self.model.joint("needle_free").id]
        if not self.dynamic_tips:
            self.tipA = self.model.body("tipA").mocapid[0]
            self.tipB = self.model.body("tipB").mocapid[0]
        self.tray = self.model.equality("tray_hold").id
        self.graspA = self.model.equality("graspA").id
        self.graspB = self.model.equality("graspB").id
        # Forward once before capturing the rest shape: flexvert_xpos is zeroed
        # until the first kinematics pass, and a rest shape of zeros turns every
        # vertex into a 60 mm "deformation" the moment the episode resumes.
        mujoco.mj_forward(self.model, self.data)
        self.membrane_rest = np.array(self.data.flexvert_xpos, dtype=float).copy()
        self.membrane_centre = np.asarray(self.entry_xy, dtype=float)[:2]
        if self.has_tissue:
            expected = expected_element_count(6, 24, WOUND_CHANNEL_RADIUS, 0.012)
            self.connectivity = membrane_connectivity_report(
                self.model, self.data, np.asarray(self.entry_xy, dtype=float)[:2],
                WOUND_CHANNEL_RADIUS, expected)
            assert self.connectivity["passes"], (
                "the rebuilt membrane is not the membrane that was specified: "
                + ", ".join(f"{key}={value}" for key, value in self.connectivity.items()))
        self.rebuilds += 1
        self.rebuild_seconds = time.perf_counter() - start

    def settle_after_rebuild(self, tol_mm: float = 0.02, run: int = 5,
                             max_steps: int = 200) -> dict:
        """Step the rebuilt scene until the membrane stops moving, and say how long.

        "It did not NaN" is not a stable state. This holds the controls still and
        steps until the largest vertex movement in a control step falls below
        `tol_mm` for `run` consecutive steps, and reports the step count, the
        residual and whether it converged inside `max_steps`.
        """
        if not self.has_tissue:
            return {"converged": False, "steps": 0, "residual_mm": None}
        previous = np.array(self.data.flexvert_xpos, dtype=float).copy()
        below = 0
        moved = 0.0
        for step in range(1, max_steps + 1):
            mujoco.mj_step(self.model, self.data)
            current = np.array(self.data.flexvert_xpos, dtype=float)
            moved = float(np.max(np.linalg.norm(current - previous, axis=1)) * 1000.0)
            previous = current
            below = below + 1 if moved <= tol_mm else 0
            if below >= run:
                return {"converged": True, "steps": step, "residual_mm": round(moved, 4)}
        return {"converged": False, "steps": max_steps, "residual_mm": round(moved, 4)}

    def membrane_deformation_mm(self) -> float:
        """Furthest a membrane vertex has moved from where it was placed.

        Reported in two parts, because after the cut they are different
        measurements. The rim is the ring of vertices nearest the hole: once the
        thread is through, the rim is dragged by the thread and the number stops
        being about tissue at all. The sheet is everything else, and that is the
        part that stands for tissue being pushed. The two are tracked separately
        so neither can be quoted as the other.
        """
        if not self.has_tissue or self.membrane_rest is None:
            return 0.0
        current = np.array(self.data.flexvert_xpos, dtype=float)
        if current.shape != self.membrane_rest.shape:
            return self.max_membrane_deformation_mm
        moved = np.linalg.norm(current - self.membrane_rest, axis=1) * 1000.0
        radius = np.linalg.norm(self.membrane_rest[:, :2] - self.membrane_centre, axis=1)
        span = float(radius.max() - radius.min())
        rim = radius <= radius.min() + 0.25 * span
        if np.any(~rim):
            self.max_membrane_deformation_mm = max(
                self.max_membrane_deformation_mm, float(moved[~rim].max()))
        if np.any(rim):
            self.max_rim_displacement_mm = max(
                self.max_rim_displacement_mm, float(moved[rim].max()))
        return self.max_membrane_deformation_mm

    def rim_displacement_mm(self) -> float:
        """Furthest the hole edge has been dragged, in millimetres."""
        self.membrane_deformation_mm()
        return self.max_rim_displacement_mm

    def thread_stretch(self) -> float:
        """Longest thread segment divided by its rest length."""
        if not self.has_thread:
            return 0.0
        worst = 1.0
        for index in range(THREAD_SEGMENTS - 1):
            first = np.array(self.data.xpos[self.model.body(f"thread{index}").id])
            second = np.array(self.data.xpos[self.model.body(f"thread{index + 1}").id])
            worst = max(worst, float(np.linalg.norm(second - first)) / THREAD_SEGMENT)
        return worst

    def thread_attached(self, tol_mm: float = 2.0) -> bool:
        """Is the thread actually on the needle, or only not broken?

        This used to answer "is thread0 not NaN", which a chain lying free on the
        tray passes. The thread is welded to the needle's tail in the scene now, so
        the question can be asked of the geometry: thread0's body sits on the tail.
        """
        if not self.has_thread:
            return False
        origin = np.array(self.data.xpos[self.model.body("thread0").id], dtype=float)
        if np.isnan(origin).any():
            return False
        return float(np.linalg.norm(origin - self.needle_tail())) <= tol_mm / 1000.0

    def _rcm_error(self, trocar: np.ndarray, tip: np.ndarray) -> float:
        axis = tip - trocar
        norm = float(np.linalg.norm(axis))
        if norm < 1e-9:
            return norm
        return float(np.linalg.norm(np.cross(trocar - tip, axis / norm)))

    # ---------------------------------------------------------------- grasp
    def _set_grasp(self, which: int, active: bool) -> None:
        """Grasp: a weld on a dynamic tip, a captured offset on a mocap tip."""
        if self.dynamic_tips:
            equality = self.graspA if which == 0 else self.graspB
            if active:
                tip_name = "tipA" if which == 0 else "tipB"
                tip_pos = np.array(self.data.xpos[self.model.body(tip_name).id])
                tip_mat = np.array(self.data.xmat[self.model.body(tip_name).id]).reshape(3, 3)
                needle_pos = np.array(self.data.xpos[self.needle_body])
                needle_mat = np.array(self.data.xmat[self.needle_body]).reshape(3, 3)
                # A weld's relative pose lives at eq_data[3:6] (position) and
                # [6:10] (quaternion as x y z w). Writing it to [0:3] and [3:7],
                # which is where this code first put it, lands in the anchor and
                # half the quaternion and the constraint then does nothing useful.
                self.model.eq_data[equality][3:6] = tip_mat.T @ (needle_pos - tip_pos)
                w, x, y, z = _matrix_to_quat(tip_mat.T @ needle_mat)
                self.model.eq_data[equality][6:10] = [w, x, y, z]
                # Two rigid welds on one needle over-constrain it, so a handover is
                # a transfer: the new weld takes over and the old one lets go in the
                # same step. A real simultaneous grasp is compliant enough not to
                # need that; a pair of rigid constraints is not.
                other = 1 - which
                self.data.eq_active[self.graspA if other == 0 else self.graspB] = 0
                if other == 0:
                    self.held_a = False
                else:
                    self.held_b = False
            self.data.eq_active[equality] = 1 if active else 0
            return
        if active:
            tip_pos = np.array(self.data.xpos[self.model.body("tipA" if which == 0 else "tipB").id])
            tip_mat = np.array(self.data.xmat[self.model.body("tipA" if which == 0 else "tipB").id]).reshape(3, 3)
            needle_pos = np.array(self.data.xpos[self.needle_body])
            needle_mat = np.array(self.data.xmat[self.needle_body]).reshape(3, 3)
            self.grasp_offset[which] = tip_mat.T @ (needle_pos - tip_pos)
            self.grasp_rotation[which] = tip_mat.T @ needle_mat
        else:
            self.grasp_offset[which] = None
            self.grasp_rotation[which] = None

    def _read_tips(self) -> None:
        """With dynamic tips the tool is where the physics put it, not where it was told."""
        if not self.dynamic_tips:
            return
        self.tip_a = np.array(self.data.xpos[self.model.body("tipA").id], dtype=float)
        self.tip_b = np.array(self.data.xpos[self.model.body("tipB").id], dtype=float)

    def _update_grasps(self) -> None:
        for which in (0, 1):
            jaw = self.jaw_a if which == 0 else self.jaw_b
            tip = self.tip_a if which == 0 else self.tip_b
            held = self.held_a if which == 0 else self.held_b
            site = self.grasp_site(which)
            near = float(np.linalg.norm(site - tip)) < GRASP_RADIUS
            if not held and jaw < 0.4 and near:
                self._set_grasp(which, True)
                if which == 0:
                    self.data.eq_active[self.tray] = 0  # lifted out of the tray
                if which == 0:
                    self.held_a = True
                else:
                    self.held_b = True
            elif held and jaw > 0.6:
                self._set_grasp(which, False)
                if which == 0:
                    self.held_a = False
                else:
                    self.held_b = False

    def _carry_needle(self) -> None:
        """Put the needle where the holding instrument holds it.

        The needle's pose is written from the instrument's tip pose every substep,
        so its motion is the instrument's motion. Contacts with the membrane are
        still computed and the membrane still deforms, but the needle is not
        pushed back by them: a prescribed pose cannot be resisted. That is the
        same bargain the block task makes, and it is why no puncture force is
        reported.
        """
        if self.dynamic_tips:
            return  # the weld carries it; writing a pose as well would fight it
        for which in (0, 1):
            held = self.held_a if which == 0 else self.held_b
            if not held:
                continue
            tip = self.tip_a if which == 0 else self.tip_b
            roll = self.roll_a if which == 0 else self.roll_b
            rotation = _rotation_y(roll)
            offset = self.grasp_offset[which]
            relative = self.grasp_rotation[which]
            if offset is None or relative is None:
                continue
            position = tip + rotation @ offset
            orientation = rotation @ relative
            quat = _matrix_to_quat(orientation)
            q = self.needle_qpos
            self.data.qpos[q:q + 3] = position
            self.data.qpos[q + 3:q + 7] = quat
            self.data.qvel[self.needle_qvel:self.needle_qvel + 6] = 0.0

    # -------------------------------------------------------------- control
    def move_tool(self, which: int, target: np.ndarray, roll: float | None = None) -> None:
        """Command a tool pose directly, the way the scripted expert does.

        The action interface below is the one an agent would learn against; this
        one exists so a scripted sequence can be expressed as poses instead of a
        thousand small deltas, and it clamps to the same reachable cone.
        """
        if which == 0:
            self.tip_a = cone_clamp_at(TROCAR_A, np.asarray(target, dtype=float))
            if roll is not None:
                self.roll_a = float(roll)
        else:
            self.tip_b = cone_clamp_at(TROCAR_B, np.asarray(target, dtype=float))
            if roll is not None:
                self.roll_b = float(roll)
        self._place_tips()

    def settle(self, steps: int = 1) -> None:
        for _ in range(steps):
            self._update_grasps()
            for _ in range(SUBSTEPS):
                self._place_tips()
                self._carry_needle()
                mujoco.mj_step(self.model, self.data)
            self._place_tips()
            self.steps += 1
            self._record()

    def step(self, action: np.ndarray):
        action = np.clip(np.asarray(action, dtype=float), -1.0, 1.0)
        self.tip_a = cone_clamp_at(TROCAR_A, self.tip_a + np.array([action[0] * ACTION_XY, action[1] * ACTION_XY, action[2] * ACTION_Z]))
        self.jaw_a = float(np.clip(self.jaw_a + action[3] * JAW_RATE, 0.0, 1.0))
        self.roll_a += action[4] * ACTION_ROLL
        self.tip_b = cone_clamp_at(TROCAR_B, self.tip_b + np.array([action[5] * ACTION_XY, action[6] * ACTION_XY, action[7] * ACTION_Z]))
        self.jaw_b = float(np.clip(self.jaw_b + action[8] * JAW_RATE, 0.0, 1.0))
        self.roll_b += action[9] * ACTION_ROLL
        self._update_grasps()
        for _ in range(SUBSTEPS):
            self._place_tips()
            self._carry_needle()
            mujoco.mj_step(self.model, self.data)
        self._place_tips()
        self.steps += 1
        self._record()
        info = self.info()
        return self.observation(), 1.0 if info["complete"] else -0.01, bool(info["complete"] or self.steps >= MAX_STEPS), info

    def _record(self) -> None:
        tip = self.needle_tip()
        self.max_rcm_error = max(
            self.max_rcm_error,
            self._rcm_error(TROCAR_A, self.tip_a),
            self._rcm_error(TROCAR_B, self.tip_b),
        )
        self.min_tip_z = min(self.min_tip_z, float(tip[2]))
        if not self.puncture and tip[2] < MEMBRANE_Z - 0.0005:
            self.puncture = True
            self.entry_xy = tip[:2].copy()
            self.channel = np.array([tip[0], tip[1], MEMBRANE_Z], dtype=float)
        # The membrane tears after the needle has pushed it down, not the instant
        # the tip touches it: a sheet that opens on contact never deforms, which
        # is what the deformation guard caught at 0.685 mm.
        if (self.has_tissue and self.puncture and self.rebuilds == 0
                and tip[2] < MEMBRANE_Z - TEAR_DEPTH):
            self._cut_at_puncture()
        self._update_channel()

    def _assign_collision_bits(self) -> None:
        """Give the membrane and the thread their own collision bits.

        `flexcomp` does not take `contype`/`conaffinity` in the XML, so the
        membrane's bits are set on the compiled model. The thread collides with
        the membrane and the needle but not with itself: a chain of capsules that
        collides with its own neighbours fights every contact it makes.
        """
        for geom in range(self.model.ngeom):
            name = mujoco.mj_id2name(self.model, mujoco.mjtObj.mjOBJ_GEOM, geom) or ""
            if name.startswith("threadgeom"):
                self.model.geom_contype[geom] = THREAD_BIT
                self.model.geom_conaffinity[geom] = NEEDLE_BIT | MEMBRANE_BIT
            elif name.startswith("tissue"):
                self.model.geom_contype[geom] = MEMBRANE_BIT
                self.model.geom_conaffinity[geom] = NEEDLE_BIT | THREAD_BIT

    def _update_channel(self) -> None:
        """Let the thread pass through the wound, and only there.

        The membrane is a pinned grid with no cut in it, so a thread with
        collisions on can only lie on top of it. The channel stands in for the
        cut: thread segments inside the cylinder the needle opened lose their
        collision bits and can be pulled through, while every other segment keeps
        them and still rests on the tissue. This is a collision region, not a hole
        in the mesh - the mesh is not cut, and the membrane's deformation at the
        puncture is what stands in for tissue being pushed aside.
        """
        if not self.has_thread:
            return
        if self.channel is None:
            for index in range(THREAD_SEGMENTS):
                geom = self.model.geom(f"threadgeom{index}").id
                self.model.geom_contype[geom] = THREAD_BIT
                self.model.geom_conaffinity[geom] = NEEDLE_BIT | MEMBRANE_BIT
            self.channel_segments = 0
            return
        inside = 0
        for index in range(THREAD_SEGMENTS):
            geom = self.model.geom(f"threadgeom{index}").id
            centre = np.array(self.data.geom_xpos[geom], dtype=float)
            radial = float(np.linalg.norm(centre[:2] - self.channel[:2]))
            vertical = abs(float(centre[2]) - MEMBRANE_Z)
            if radial <= WOUND_CHANNEL_RADIUS and vertical <= WOUND_CHANNEL_DEPTH:
                self.model.geom_contype[geom] = 0
                self.model.geom_conaffinity[geom] = 0
                inside += 1
            else:
                self.model.geom_contype[geom] = THREAD_BIT
                self.model.geom_conaffinity[geom] = NEEDLE_BIT | MEMBRANE_BIT
        self.channel_segments = inside

    def thread_through_mm(self) -> float:
        """How far thread has been pulled through the wound, in millimetres.

        Through the wound, not merely below its plane. The old version took the
        lowest thread segment anywhere and measured it against the membrane's
        height, so a chain hanging 45 mm to the side of the tissue scored as
        "thread through" the moment it dropped past that plane. A segment counts
        here only if it is inside the wound channel's radius of the entry point.
        """
        if not self.has_thread or self.entry_xy is None:
            return 0.0
        deepest = 0.0
        for index in range(THREAD_SEGMENTS):
            position = np.array(self.data.geom_xpos[self.model.geom(f"threadgeom{index}").id], dtype=float)
            if float(np.linalg.norm(position[:2] - self.entry_xy[:2])) > WOUND_CHANNEL_RADIUS:
                continue
            deepest = max(deepest, MEMBRANE_Z - float(position[2]))
        return max(0.0, deepest * 1000.0)

    def thread_closest_mm(self) -> float:
        """How near the thread comes to the wound's centre in the membrane plane.

        The wound is a hole of WOUND_CHANNEL_RADIUS; a thread that never comes
        inside that radius was never going to pass through it, whatever its
        height relative to the membrane.
        """
        if not self.has_thread or self.entry_xy is None:
            return float("nan")
        return min(float(np.linalg.norm(np.array(self.data.geom_xpos[self.model.geom(f"threadgeom{index}").id], dtype=float)[:2]
                                        - self.entry_xy[:2])) * 1000.0
                   for index in range(THREAD_SEGMENTS))

    # ----------------------------------------------------------------- info
    def bite_depth_mm(self) -> float:
        """How far the needle tip got below the membrane, in millimetres."""
        return max(0.0, (MEMBRANE_Z - self.min_tip_z) * 1000.0)

    def entry_error_mm(self) -> float:
        if self.entry_xy is None:
            return float("nan")
        return float(np.linalg.norm(self.entry_xy - ENTRY_TARGET_XY) * 1000.0)

    def info(self) -> dict:
        return {
            "handover": bool(self.held_b and not self.held_a),
            "puncture": bool(self.puncture),
            "complete": bool(self.puncture and self.bite_depth_mm() >= 1.5),
            "bite_depth_mm": round(self.bite_depth_mm(), 3),
            "entry_error_mm": round(self.entry_error_mm(), 3) if self.entry_xy is not None else None,
            "steps": self.steps,
            "max_rcm_error_mm": round(self.max_rcm_error * 1000.0, 6),
            "thread_stretch": round(self.thread_stretch(), 4),
            "membrane_deformation_mm": round(self.membrane_deformation_mm(), 3),
            "thread_attached": self.thread_attached(),
            "thread_through_mm": round(self.thread_through_mm(), 3),
            "thread_closest_mm": round(self.thread_closest_mm(), 3),
            # Retired: this task has no channel in the sense that counted. The
            # thread hangs from the needle's tail and follows it through the hole
            # the needle opened; nothing is pulled through a channel. A permanent
            # zero that everyone learns to ignore is worse than no column.
            "rim_displacement_mm": round(self.rim_displacement_mm(), 3),
            "rebuilds": int(self.rebuilds),
        }

    def render_frame(self) -> np.ndarray:
        renderer = mujoco.Renderer(self.model, self.height, self.width)
        camera = mujoco.MjvCamera()
        camera.lookat = np.array([-0.030, 0.0, 0.04])
        camera.distance = 0.32
        camera.azimuth = 90.0
        camera.elevation = -60.0
        renderer.update_scene(self.data, camera)
        frame = renderer.render()
        renderer.close()
        return frame

    def close(self) -> None:
        return None


# Where the tip crosses the membrane when the arc centre sits at DRIVE_CENTRE:
# z = c_z + R sin(phi) = MEMBRANE_Z gives phi = -48.6 degrees for R = 8 mm.
ENTRY_TARGET_XY = np.array([
    DRIVE_CENTRE[0] + NEEDLE_RADIUS * math.cos(math.asin((MEMBRANE_Z - DRIVE_CENTRE[2]) / NEEDLE_RADIUS)),
    DRIVE_CENTRE[1],
])


def _rotation_y(angle: float) -> np.ndarray:
    cos, sin = math.cos(angle), math.sin(angle)
    return np.array([[cos, 0.0, sin], [0.0, 1.0, 0.0], [-sin, 0.0, cos]])


def _matrix_to_quat(matrix: np.ndarray) -> list[float]:
    """Rotation matrix to a (w, x, y, z) quaternion, MuJoCo's order."""
    trace = float(np.trace(matrix))
    if trace > 0.0:
        scale = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * scale
        x = (matrix[2, 1] - matrix[1, 2]) / scale
        y = (matrix[0, 2] - matrix[2, 0]) / scale
        z = (matrix[1, 0] - matrix[0, 1]) / scale
    elif matrix[0, 0] > matrix[1, 1] and matrix[0, 0] > matrix[2, 2]:
        scale = math.sqrt(1.0 + matrix[0, 0] - matrix[1, 1] - matrix[2, 2]) * 2.0
        w = (matrix[2, 1] - matrix[1, 2]) / scale
        x = 0.25 * scale
        y = (matrix[0, 1] + matrix[1, 0]) / scale
        z = (matrix[0, 2] + matrix[2, 0]) / scale
    elif matrix[1, 1] > matrix[2, 2]:
        scale = math.sqrt(1.0 + matrix[1, 1] - matrix[0, 0] - matrix[2, 2]) * 2.0
        w = (matrix[0, 2] - matrix[2, 0]) / scale
        x = (matrix[0, 1] + matrix[1, 0]) / scale
        y = 0.25 * scale
        z = (matrix[1, 2] + matrix[2, 1]) / scale
    else:
        scale = math.sqrt(1.0 + matrix[2, 2] - matrix[0, 0] - matrix[1, 1]) * 2.0
        w = (matrix[1, 0] - matrix[0, 1]) / scale
        x = (matrix[0, 2] + matrix[2, 0]) / scale
        y = (matrix[1, 2] + matrix[2, 1]) / scale
        z = 0.25 * scale
    quat = np.array([w, x, y, z])
    return list(quat / np.linalg.norm(quat))
