"""Organ surfaces from a segmentation mask, used as keep-out volumes.

The supervisor protects a patient with hand-written spheres: a nerve is a sphere,
a vessel is a sphere, a root is a sphere. That is a stand-in, and it is the wrong
shape for anything that is not round. This module turns a real mask into a
surface and makes that surface a fixture the supervisor can evaluate, so the
protected volume is the organ's own shape rather than a sphere that either
protects too much or too little.

The masks this is written for come from TotalSegmentator run on a public,
openly licensed CT. They are anatomy for the library - a plausibility-checked
segmentation, not a radiological read - and nothing here is a clinical claim.

Cost is the thing that decides whether this is usable: the supervisor evaluates
fixtures on every command, so a surface with a hundred thousand triangles would
make the safety path the slowest part of the loop. Every mesh is decimated to a
stated triangle budget and the per-command cost is measured rather than assumed.
Measured on real masks from one abdominal CT: the liver arrives at 106,264
triangles and 87,903 mm2, decimates to 596 triangles while keeping 87% of its
area, and costs 244 us per command; all eight organs together cost 1.81 ms, about
9% of a 50 Hz control loop. See docs/ANATOMY.md.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

from .fixtures import Fixture, FixtureSet, FixtureViolation
from .linalg import Vec3


# ------------------------------------------------------------------- masks
@dataclass(frozen=True)
class OrganMask:
    """A binary mask with its voxel spacing, in millimetres."""

    name: str
    voxels: np.ndarray
    spacing_mm: tuple[float, float, float]

    @property
    def voxel_count(self) -> int:
        return int(np.count_nonzero(self.voxels))

    @property
    def volume_ml(self) -> float:
        return self.voxel_count * self.spacing_mm[0] * self.spacing_mm[1] * self.spacing_mm[2] / 1000.0

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "voxels": self.voxel_count,
            "volume_ml": round(self.volume_ml, 2),
            "spacing_mm": [round(value, 4) for value in self.spacing_mm],
        }


def load_mask(path: str, name: str = "") -> OrganMask:
    """Read a NIfTI mask. Only the binary part matters here."""
    import nibabel as nib

    image = nib.load(path)
    data = np.asarray(image.dataobj)
    spacing = tuple(float(value) for value in image.header.get_zooms()[:3])
    return OrganMask(name or str(path).split("/")[-1].split(".")[0], data > 0, spacing)


# ------------------------------------------------------------------ meshes
@dataclass
class Mesh:
    """A triangle surface in metres."""

    vertices: np.ndarray  # (N, 3)
    faces: np.ndarray  # (M, 3) of vertex indices

    @property
    def triangle_count(self) -> int:
        return int(len(self.faces))

    def area_mm2(self) -> float:
        a = self.vertices[self.faces[:, 0]]
        b = self.vertices[self.faces[:, 1]]
        c = self.vertices[self.faces[:, 2]]
        return float(np.sum(np.linalg.norm(np.cross(b - a, c - a), axis=1)) / 2.0 * 1e6)

    def bounds_mm(self) -> tuple[list[float], list[float]]:
        return (
            [round(float(value) * 1000.0, 2) for value in self.vertices.min(axis=0)],
            [round(float(value) * 1000.0, 2) for value in self.vertices.max(axis=0)],
        )

    def to_dict(self) -> dict[str, object]:
        low, high = self.bounds_mm()
        return {
            "vertices": int(len(self.vertices)),
            "triangles": self.triangle_count,
            "area_mm2": round(self.area_mm2(), 1),
            "bounds_mm": [low, high],
        }


def surface_from_mask(mask: OrganMask, *, level: float = 0.5, step: int = 1) -> Mesh:
    """Marching cubes over the mask, in metres, optionally subsampled by ``step``."""
    from skimage import measure

    voxels = mask.voxels[::step, ::step, ::step].astype(np.float32)
    if voxels.sum() == 0:
        raise ValueError(f"{mask.name}: the mask is empty")
    spacing = tuple(value * step / 1000.0 for value in mask.spacing_mm)
    vertices, faces, _, _ = measure.marching_cubes(voxels, level=level, spacing=spacing)
    return Mesh(np.asarray(vertices, dtype=float), np.asarray(faces, dtype=np.int64))


def decimate(mesh: Mesh, target_triangles: int) -> Mesh:
    """Vertex clustering: snap vertices to a grid and drop the triangles that collapse.

    It is not the best decimation there is - it does not preserve curvature the way
    a quadric-error method does - but it is exact about its budget, it needs no
    dependency beyond NumPy, and for a keep-out volume the shape matters more than
    the triangle quality.
    """
    if mesh.triangle_count <= target_triangles:
        return mesh
    extent = mesh.vertices.max(axis=0) - mesh.vertices.min(axis=0)
    # Clustering does not predict its own output size, so the cell size is
    # searched from coarse to fine and the first candidate inside the budget wins.
    # Guessing once gives a mesh twice the budget that was asked for.
    best = _cluster(mesh, extent * 0.5)
    for fraction in (0.25, 0.12, 0.06, 0.03, 0.015, 0.008, 0.004, 0.002):
        candidate = _cluster(mesh, extent * fraction)
        if candidate.triangle_count > target_triangles:
            break
        best = candidate
    return best


def _cluster(mesh: Mesh, cell: np.ndarray) -> Mesh:
    cell = np.maximum(cell, 1e-9)
    keys = np.floor((mesh.vertices - mesh.vertices.min(axis=0)) / cell).astype(np.int64)
    _, inverse = np.unique(keys, axis=0, return_inverse=True)
    new_vertices = np.zeros((inverse.max() + 1, 3))
    counts = np.zeros(inverse.max() + 1)
    np.add.at(new_vertices, inverse, mesh.vertices)
    np.add.at(counts, inverse, 1)
    new_vertices /= counts[:, None]
    new_faces = inverse[mesh.faces]
    keep = (new_faces[:, 0] != new_faces[:, 1]) & (new_faces[:, 1] != new_faces[:, 2]) & (new_faces[:, 0] != new_faces[:, 2])
    return Mesh(new_vertices, new_faces[keep])


# ---------------------------------------------------------------- fixtures
def _closest_point_on_triangle(point: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Vectorised closest point on each triangle to one point (Ericson's method)."""
    ab = b - a
    ac = c - a
    ap = point - a
    d1 = np.einsum("ij,ij->i", ab, ap)
    d2 = np.einsum("ij,ij->i", ac, ap)
    bp = point - b
    d3 = np.einsum("ij,ij->i", ab, bp)
    d4 = np.einsum("ij,ij->i", ac, bp)
    cp = point - c
    d5 = np.einsum("ij,ij->i", ab, cp)
    d6 = np.einsum("ij,ij->i", ac, cp)
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        denom = va + vb + vc
        v = np.where(denom != 0, vb / denom, 0.0)
        w = np.where(denom != 0, vc / denom, 0.0)
    result = a + ab * v[:, None] + ac * w[:, None]
    # region checks, in the order Ericson gives them
    mask_b = (d1 <= 0) & (d2 <= 0)
    result[mask_b] = a[mask_b]
    mask_c = (d3 >= 0) & (d4 <= d3)
    result[mask_c] = b[mask_c]
    mask_a = (d6 >= 0) & (d5 <= d6)
    result[mask_a] = c[mask_a]
    edge_ab = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    t_ab = np.where(d1 - d3 != 0, d1 / (d1 - d3), 0.0)
    result[edge_ab] = (a + ab * t_ab[:, None])[edge_ab]
    edge_ac = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    t_ac = np.where(d2 - d6 != 0, d2 / (d2 - d6), 0.0)
    result[edge_ac] = (a + ac * t_ac[:, None])[edge_ac]
    edge_bc = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
    t_bc = np.where((d4 - d3) + (d5 - d6) != 0, (d4 - d3) / ((d4 - d3) + (d5 - d6)), 0.0)
    result[edge_bc] = (b + (c - b) * t_bc[:, None])[edge_bc]
    return result


@dataclass
class KeepOutOrgan(Fixture):
    """A protected organ, as its own surface, in metres."""

    fixture_id: str
    mesh: Mesh
    margin_m: float = 0.001
    kind: str = "keep_out_organ"
    _a: np.ndarray = field(init=False, repr=False)
    _b: np.ndarray = field(init=False, repr=False)
    _c: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.margin_m < 0:
            raise ValueError("margin must not be negative")
        self._a = self.mesh.vertices[self.mesh.faces[:, 0]]
        self._b = self.mesh.vertices[self.mesh.faces[:, 1]]
        self._c = self.mesh.vertices[self.mesh.faces[:, 2]]

    def distance_to_surface_m(self, point: Vec3) -> float:
        point = np.asarray(point, dtype=float)
        nearest = _closest_point_on_triangle(point, self._a, self._b, self._c)
        return float(np.min(np.linalg.norm(nearest - point, axis=1)))

    def _inside(self, point: Vec3) -> bool:
        """Ray cast along +x and count crossings; odd means inside."""
        point = np.asarray(point, dtype=float)
        a, b, c = self._a, self._b, self._c
        direction = np.array([1.0, 0.0, 0.0])
        edge1 = b - a
        edge2 = c - a
        h = np.cross(direction, edge2)
        det = np.einsum("ij,ij->i", edge1, h)
        valid = np.abs(det) > 1e-12
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = np.where(valid, 1.0 / det, 0.0)
        s = point - a
        u = inv * np.einsum("ij,ij->i", s, h)
        q = np.cross(s, edge1)
        v = inv * (q @ direction)
        t = inv * np.einsum("ij,ij->i", edge2, q)
        hits = valid & (u >= 0) & (u <= 1) & (v >= 0) & (u + v <= 1) & (t > 0)
        return bool(np.count_nonzero(hits) % 2 == 1)

    def evaluate(self, point: Vec3) -> FixtureViolation | None:
        distance = self.distance_to_surface_m(point)
        inside = self._inside(point)
        if inside:
            return FixtureViolation(self.fixture_id, self.kind, distance + self.margin_m, "inside the organ surface")
        if distance < self.margin_m:
            return FixtureViolation(self.fixture_id, self.kind, self.margin_m - distance, "inside the safety margin")
        return None

    def project(self, point: Vec3, previous: Vec3) -> Vec3:
        point = np.asarray(point, dtype=float)
        nearest = _closest_point_on_triangle(point, self._a, self._b, self._c)
        distances = np.linalg.norm(nearest - point, axis=1)
        index = int(np.argmin(distances))
        target = nearest[index]
        normal = target - point
        length = float(np.linalg.norm(normal))
        if length < 1e-12:
            normal = point - np.asarray(previous, dtype=float)
            length = float(np.linalg.norm(normal)) or 1.0
        # A tenth of a millimetre of clearance on top of the margin: projecting to
        # exactly the margin leaves the point a few microns inside it, because the
        # nearest-point solve and the surface itself disagree by about that much.
        outward = target + normal / length * (self.margin_m + 1e-4)
        return tuple(float(value) for value in outward)


def measure_fixture_cost(fixture: KeepOutOrgan, points: np.ndarray, repeats: int = 3) -> dict[str, float]:
    """Seconds per evaluate() call, and per call at the supervisor's rate."""
    best = math.inf
    for _ in range(repeats):
        start = time.perf_counter()
        for point in points:
            fixture.evaluate(tuple(float(value) for value in point))
        best = min(best, time.perf_counter() - start)
    per_call = best / max(1, len(points))
    return {
        "per_command_us": round(per_call * 1e6, 1),
        "commands_per_second": round(1.0 / per_call, 1) if per_call > 0 else float("inf"),
        "triangles": fixture.mesh.triangle_count,
    }


def synthetic_organ_mask(shape: tuple[int, int, int] = (40, 40, 40), spacing_mm: tuple[float, float, float] = (1.5, 1.5, 1.5), name: str = "synthetic") -> OrganMask:
    """An ellipsoid, for testing the pipeline without a patient."""
    grid = np.indices(shape).astype(float)
    centre = (np.array(shape) - 1) / 2.0
    radii = np.array(shape) * 0.35
    distance = np.sqrt(((grid - centre[:, None, None, None]) ** 2 / radii[:, None, None, None] ** 2).sum(axis=0))
    return OrganMask(name, distance <= 1.0, spacing_mm)


# ------------------------------------------------------------- fixture set
def fixture_set_from_masks(
    masks: "list[OrganMask]",
    *,
    budget: int = 800,
    margin_mm: float = 1.0,
    step: int = 1,
) -> tuple[FixtureSet, dict[str, dict[str, object]]]:
    """Build the supervisor's keep-out set from masks, and report what it cost.

    One organ becomes one fixture at a stated triangle budget, so the set has a
    predictable cost per command rather than a cost that depends on how detailed
    the segmentation happened to be.
    """
    fixtures: list[Fixture] = []
    report: dict[str, dict[str, object]] = {}
    for mask in masks:
        surface = surface_from_mask(mask, step=step)
        reduced = decimate(surface, budget)
        fixtures.append(KeepOutOrgan(mask.name, reduced, margin_m=float(margin_mm) / 1000.0))
        report[mask.name] = {
            "mask": mask.to_dict(),
            "surface": surface.to_dict(),
            "fixture": reduced.to_dict(),
        }
    return FixtureSet(tuple(fixtures)), report


def surface_patch(mesh: Mesh, centre_m: Vec3, radius_m: float) -> Mesh:
    """The part of a surface inside a sphere: a patch of organ to work on.

    Cutting a patch out of a real surface is what turns "a flat membrane" into
    "this piece of this liver", which is the difference between a task that looks
    like suturing and one that has the geometry of it.
    """
    centre = np.asarray(centre_m, dtype=float)
    distance = np.linalg.norm(mesh.vertices - centre, axis=1)
    inside = distance <= radius_m
    faces = mesh.faces[np.all(inside[mesh.faces], axis=1)]
    if len(faces) == 0:
        # A centre inside a closed surface has no surface within a small radius;
        # snap it to the nearest vertex and try once, because a patch is always
        # wanted on the surface, never in the middle of an organ.
        centre = mesh.vertices[int(np.argmin(distance))]
        distance = np.linalg.norm(mesh.vertices - centre, axis=1)
        inside = distance <= radius_m
        faces = mesh.faces[np.all(inside[mesh.faces], axis=1)]
    if len(faces) == 0:
        raise ValueError("no triangles fall inside that patch")
    used = np.unique(faces)
    remap = {int(old): new for new, old in enumerate(used)}
    vertices = mesh.vertices[used]
    renumbered = np.array([[remap[int(index)] for index in face] for face in faces], dtype=np.int64)
    return Mesh(vertices, renumbered)


# ------------------------------------------------------------- flex grid
@dataclass(frozen=True)
class GridPatch:
    """A surface patch resampled onto a regular grid, ready to deform.

    A MuJoCo flex body and most deformable models want a structured grid: rows
    and columns, every vertex in the same lattice, so the solver can index
    neighbours without a topology lookup. A patch cut out of a mask is an
    irregular triangle soup, which is fine as a keep-out surface and wrong as a
    thing to sew. This resamples one into the other and measures what the
    resampling cost in shape.
    """

    mesh: Mesh
    rows: int
    cols: int
    origin_m: np.ndarray
    axis_u: np.ndarray
    axis_v: np.ndarray
    normal: np.ndarray
    spacing_m: float
    misses: int
    rms_mm: float
    max_mm: float

    def to_dict(self) -> dict[str, object]:
        return {
            "rows": self.rows,
            "cols": self.cols,
            "vertices": int(len(self.mesh.vertices)),
            "triangles": self.mesh.triangle_count,
            "spacing_mm": round(self.spacing_m * 1000.0, 3),
            "area_mm2": round(self.mesh.area_mm2(), 1),
            "misses": self.misses,
            "rms_mm": round(self.rms_mm, 4),
            "max_mm": round(self.max_mm, 4),
        }


def patch_frame(patch: Mesh) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Centre, two in-plane axes and the normal for a patch, by principal axes."""
    centre = patch.vertices.mean(axis=0)
    centred = patch.vertices - centre
    _, _, vh = np.linalg.svd(centred, full_matrices=False)
    axis_u = vh[0] / np.linalg.norm(vh[0])
    axis_v = vh[1] / np.linalg.norm(vh[1])
    normal = np.cross(axis_u, axis_v)
    normal /= np.linalg.norm(normal)
    return centre, axis_u, axis_v, normal


def _ray_hits(origin: np.ndarray, direction: np.ndarray, mesh: Mesh) -> float:
    """Distance along `direction` to the nearest triangle hit, NaN for a miss.

    Moller-Trumbore, vectorised over the triangles: a patch is a few thousand
    triangles, so one pass per grid point is cheap enough to run without a
    spatial index.
    """
    a = mesh.vertices[mesh.faces[:, 0]]
    b = mesh.vertices[mesh.faces[:, 1]]
    c = mesh.vertices[mesh.faces[:, 2]]
    edge1 = b - a
    edge2 = c - a
    pvec = np.cross(direction, edge2)
    det = np.einsum("ij,ij->i", edge1, pvec)
    keep = np.abs(det) > 1e-14
    inv = np.zeros_like(det)
    inv[keep] = 1.0 / det[keep]
    tvec = origin - a
    u = np.einsum("ij,ij->i", tvec, pvec) * inv
    qvec = np.cross(tvec, edge1)
    v = np.einsum("j,ij->i", direction, qvec) * inv
    t = np.einsum("ij,ij->i", edge2, qvec) * inv
    hit = keep & (u >= 0.0) & (v >= 0.0) & (u + v <= 1.0) & (t > 0.0)
    if not np.any(hit):
        return float("nan")
    return float(np.min(t[hit]))


def resample_to_grid(patch: Mesh, rows: int = 21, cols: int = 21) -> GridPatch:
    """Resample a patch onto a rows-by-cols lattice that follows its surface.

    The lattice is laid out in the patch's principal plane, sized to the largest
    square that still lands on the surface everywhere, and each lattice point is
    cast onto the surface along the plane normal. The patch's curvature survives
    as a height field; what is lost is the boundary, which is now a rectangle.
    """
    if rows < 2 or cols < 2:
        raise ValueError("a grid needs at least two rows and two columns")
    centre, axis_u, axis_v, normal = patch_frame(patch)
    local = patch.vertices - centre
    u = local @ axis_u
    v = local @ axis_v
    half = 0.5 * float(min(u.max() - u.min(), v.max() - v.min()))
    u_mid = 0.5 * float(u.max() + u.min())
    v_mid = 0.5 * float(v.max() + v.min())
    lift = 0.05

    def lattice(half_size: float) -> tuple[np.ndarray, int]:
        su = np.linspace(u_mid - half_size, u_mid + half_size, cols)
        sv = np.linspace(v_mid - half_size, v_mid + half_size, rows)
        points = np.zeros((rows * cols, 3))
        misses = 0
        index = 0
        for vv in sv:
            for uu in su:
                base = centre + axis_u * uu + axis_v * vv
                t = _ray_hits(base + normal * lift, -normal, patch)
                if not np.isfinite(t):
                    misses += 1
                    points[index] = base
                else:
                    points[index] = base + normal * (lift - t)
                index += 1
        return points, misses

    # Shrink the square until every lattice point finds the surface. A patch cut
    # by a sphere is a disc, so the answer sits near 1/sqrt(2) of the half-width,
    # but the search measures it rather than assuming the shape.
    low, high = 0.0, half
    points, misses = lattice(high)
    best = (high, points, misses)
    if misses:
        for _ in range(18):
            mid = 0.5 * (low + high)
            points, misses = lattice(mid)
            if misses == 0:
                low, best = mid, (mid, points, misses)
            else:
                high = mid
        if best[2] != 0:
            low = 0.0
            best = (low, *lattice(low))
    half_used, points, misses = best

    faces = []
    for row in range(rows - 1):
        for col in range(cols - 1):
            i0 = row * cols + col
            faces.append([i0, i0 + 1, i0 + cols])
            faces.append([i0 + 1, i0 + cols + 1, i0 + cols])
    mesh = Mesh(points, np.array(faces, dtype=np.int64))

    # What the resampling cost: how far each original vertex sits from the height
    # field the lattice describes, in millimetres.
    su = np.linspace(u_mid - half_used, u_mid + half_used, cols)
    sv = np.linspace(v_mid - half_used, v_mid + half_used, rows)
    heights = ((points - centre) @ normal).reshape(rows, cols)
    residuals = []
    for vertex, uu, vv in zip(patch.vertices, u, v):
        if not (su[0] <= uu <= su[-1] and sv[0] <= vv <= sv[-1]):
            continue
        ci = int(np.clip(np.searchsorted(su, uu) - 1, 0, cols - 2))
        ri = int(np.clip(np.searchsorted(sv, vv) - 1, 0, rows - 2))
        fu = (uu - su[ci]) / (su[ci + 1] - su[ci])
        fv = (vv - sv[ri]) / (sv[ri + 1] - sv[ri])
        h = (heights[ri, ci] * (1 - fu) * (1 - fv)
             + heights[ri, ci + 1] * fu * (1 - fv)
             + heights[ri + 1, ci] * (1 - fu) * fv
             + heights[ri + 1, ci + 1] * fu * fv)
        residuals.append(abs(float((vertex - centre) @ normal) - h))
    residuals = np.array(residuals) if residuals else np.zeros(1)
    return GridPatch(
        mesh=mesh,
        rows=rows,
        cols=cols,
        origin_m=centre,
        axis_u=axis_u,
        axis_v=axis_v,
        normal=normal,
        spacing_m=float((2.0 * half_used) / max(rows - 1, cols - 1)),
        misses=misses,
        rms_mm=float(np.sqrt(np.mean(residuals ** 2)) * 1000.0),
        max_mm=float(np.max(residuals) * 1000.0),
    )
