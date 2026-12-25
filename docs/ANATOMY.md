# Organ surfaces as keep-out volumes

Written 2026-12-25 from a run of `robotic_surgery/surgical/anatomy.py` on real
masks. This is the anatomy the supervisor protects and the suturing task will
puncture.

**Attribution.** Organ surfaces segmented with TotalSegmentator 2.18.0
(Apache-2.0) from "Dataset with segmentations of 117 important anatomical
structures in 1939 CT images", DOI 10.5281/zenodo.6802613, CC BY 4.0. The masks
are a derivative work of the volume and inherit CC BY 4.0. The version is part
of the credit: 2.18.0 is what produced these masks, and a bare "TotalSegmentator"
would name the tool rather than the thing that made the files.

**What these masks are, and are not.** One clinical-routine abdominal CT,
segmented at the model's native 1.5 mm and left on the input grid (333 x 333 x
336). Non-empty, right side, right order of magnitude: that is a plausibility
check, not a radiological read. This is anatomy for the library. Nothing here is
a clinical segmentation and nothing predicts one.

## The masks

| organ | voxels | volume | full surface | area |
|---|---|---|---|---|
| liver | 391,886 | 1,322.6 mL | 106,264 tris | 87,903 mm2 |
| stomach | 57,171 | 193.0 mL | 32,334 tris | 26,402 mm2 |
| kidney_left | 45,453 | 153.4 mL | 30,956 tris | 25,111 mm2 |
| spleen | 41,731 | 140.8 mL | 24,144 tris | 19,692 mm2 |
| kidney_right | 31,277 | 105.6 mL | 22,856 tris | 18,329 mm2 |
| aorta | 22,731 | 76.7 mL | 20,648 tris | 17,502 mm2 |
| pancreas | 19,608 | 66.2 mL | 19,324 tris | 15,722 mm2 |
| gallbladder | 8,812 | 29.7 mL | 6,920 tris | 5,756 mm2 |

Marching cubes on the full-resolution masks takes about half a second per organ.
The volume figures match an independent count of the same masks to within
rounding, which is the check that the files arrived intact.

## What it costs the safety path

The supervisor evaluates fixtures on every command, so the question is not how
detailed a surface can be but how much a command can afford.

| liver budget | triangles | area kept | cost per command |
|---|---|---|---|
| 200 | 128 | 87% | 146.5 us |
| 800 | 596 | 87% | 243.6 us |
| 1,600 | 596 | 87% | 232.6 us |

Vertex clustering quantises coarsely - the search lands on 128 or 596 triangles
and nothing in between - but it holds 87% of the surface area even at 128
triangles, because a liver is a large smooth body and most of its detail is
below the size that matters for a keep-out volume.

All eight organs at an 800-triangle budget cost **1,808.5 us per command, 1.81 ms**:
about 9% of the 20 ms a 50 Hz control loop has, which leaves the rest of the loop
its budget. At the 200-400 budget the set costs roughly a third of that.

The real liver costs 243.6 us against the synthetic ellipsoid's 235 us at the same
budget - about 4% more, which is not a material difference. The ellipsoid was a
fair proxy for cost.

## The patch for the suturing task

`surface_patch` cuts the part of a surface inside a sphere, which is the piece
that replaces the flat `flexcomp` membrane in the suturing task:

| patch radius | triangles | area |
|---|---|---|
| 15 mm | 944 | 795 mm2 |
| 20 mm | 1,556 | 1,300 mm2 |
| 25 mm | 2,288 | 1,890 mm2 |

A 20 mm patch of real liver surface is 1,556 triangles, which is more than a
`flexcomp` membrane of the same size would carry - so the next step there is a
resampling of the patch onto the flex grid rather than using the triangles
directly.

## Resampling the patch onto a flex grid

A MuJoCo flex body, and most deformable models, want a structured lattice: rows
and columns with every vertex on a lattice site, so the solver can find a
vertex's neighbours without a topology lookup. A patch cut out of a mask is an
irregular triangle soup, which is right for a keep-out surface and wrong for a
thing to sew. `resample_to_grid` lays a lattice in the patch's principal plane,
shrinks it to the largest square that still lands on the surface everywhere, and
casts each lattice point onto the surface along the plane normal. The curvature
survives as a height field; the boundary does not, because it is now a rectangle.

Measured on the real liver, patch radius 20 mm (917 vertices, 1,732 triangles,
1,266 mm2):

| grid | vertices | triangles | spacing | area | RMS error | max error |
|---|---|---|---|---|---|---|
| 11x11 | 121 | 200 | 2.504 mm | 654.8 mm2 | 0.243 mm | 0.675 mm |
| 21x21 | 441 | 800 | 1.252 mm | 668.5 mm2 | 0.152 mm | 0.480 mm |
| 31x31 | 961 | 1,800 | 0.835 mm | 676.4 mm2 | 0.107 mm | 0.354 mm |

Two things to read from that table. The residual falls with spacing and is well
under a millimetre at every size, so the lattice follows the liver rather than
flattening it. The area does not grow with the grid: 668 mm2 of the patch's
1,266 mm2, because an inscribed square in a disc keeps about half of it. The
suturing task therefore sees a 26 mm square of liver, not a 40 mm disc, and the
patch radius has to be chosen with that in mind rather than assuming the lattice
covers the circle.

Resampling is a build-time step, not a per-command one: 0.4 s, 1.4 s and 3.1 s
for the three grids above, because the ray casting is a Python loop over lattice
points. That is fine for producing an asset and would not be for the control
loop, which is why the cost table above is about fixture evaluation and not this.

## Caveats that belong with these numbers

* The CT is a clinical-routine abdominal scan: the patient's arms are in the
  field of view in some slices and there is a scanner table under the body. That
  affects the volume, not the eight organ masks, so a keep-out set built from
  these masks contains no table and no arms. It is worth saying because the
  volume would be the thing a renderer would show.
* One patient, one scanner, one protocol. These surfaces say nothing about the
  range of human anatomy, and a fixture set tuned to this liver is tuned to one
  liver.
* The masks are a model output. A segmentation error becomes a keep-out volume
  error, and the supervisor would then protect the wrong shape with full
  confidence. Nothing here checks the segmentation against a radiologist.

## Reproducing

Before queueing a batch: one CT volume at 1.5 mm took **178.6 s and 24.85 GB of
peak resident memory** on 4 CPUs with no GPU. That is per volume, not per batch,
so ten volumes run one after another cost ten times the time and, if they run at
once, ten times the memory. It is the number that decides whether a second volume
is affordable on this box.

```
TotalSegmentator -i ct.nii.gz -o masks --task total --roi_subset liver spleen \
    kidney_left kidney_right aorta pancreas stomach gallbladder --ml 0 --device cpu
python3 - <<'EOF'
from robotic_surgery.surgical.anatomy import load_mask, fixture_set_from_masks
masks = [load_mask(f"masks/{name}.nii.gz", name) for name in
         ("liver", "spleen", "kidney_left", "kidney_right", "aorta", "pancreas", "stomach", "gallbladder")]
fixtures, report = fixture_set_from_masks(masks, budget=800, margin_mm=1.0)
print(report)
EOF
```

The masks themselves are not committed: they are 1.4 MB of binary that a
segmentation run regenerates, and the command above is the record of how they
were made.
