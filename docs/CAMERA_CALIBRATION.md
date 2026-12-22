# Camera calibration without a printed target

Written 2026-12-22 from a run of the code in this tree, not from intent. The
printed 120 x 90 mm sheet was the item blocking the perception milestone, so the
question this page answers is: can the camera be calibrated without printing
anything, and what accuracy does that reach?

Two routes are implemented in `robotic_surgery/surgical/camera_calibration.py`
and reachable from the CLI as `python -m robotic_surgery calibrate --route sim`
and `--route screen`.

## Why a checkerboard and not the printed sheet

The sheet in `perception.py` carries its own scale in millimetres, which is its
strength and its weakness: a printer that scales by 2% moves every number by 2%,
and paper changes size with humidity. A checkerboard is calibrated instead of
measured. The board's geometry is known exactly, the camera's parameters are the
unknowns, and the residual that remains after the fit is the error in the camera
rather than in the page.

The method is Zhang's: a plane-to-image homography per view gives two linear
constraints on the image of the absolute conic, five intrinsic parameters fall
out of those constraints over three or more views, and a Levenberg-Marquardt
bundle then minimises the reprojection error over the intrinsics, two radial
distortion terms and every view's pose. Zhang 2000 is the reference for the
method; the implementation here is ours, in NumPy, because the package already
depends on NumPy and the alternative was another imaging library.

One deliberate difference from the published pipelines: the calibration points
are the **centres of the black squares**, not the corners between them. A
centroid is the average of thousands of pixels and survives blur and slight
defocus; a corner's position depends on how sharply two edges meet, which is
exactly what a display makes uncertain. The planar point set is equally valid
for Zhang's method. The cost is that a centroid moves under perspective by a
fraction of a pixel (a square seen at an angle projects to a trapezoid whose
centroid is not the projection of the square's centre), and that cost is visible
in the numbers below rather than argued away.

## Route 1: the board rendered into the scene

`render_checkerboard` draws the board through the camera model itself - rays,
radial distortion and all - so the image carries the same distortion the solver
is expected to recover. The corners' positions are known twice: from the camera
that drew them (exact) and from the pixels (measured). Calibrating both and
comparing each with the truth separates the solver from the detector.

Run: 960 x 720 frame, truth fx = fy = 900, principal point 480, 360, k1 =
-0.18, k2 = +0.06, board 8 x 6 squares of 15 mm, five views at 260 mm, rendered
with a one-pixel blur and Gaussian noise of 2 levels.

| | exact corners | detected centroids |
|---|---|---|
| fx | 900.00 (0.0000%) | 903.74 (+0.42%) |
| principal point error | 0.00 px | 0.31 px |
| k1 | -0.1800 (0.0) | -0.1840 (-0.4%) |
| k2 | +0.0600 (0.0) | +0.1381 |
| RMS reprojection | 0.00e+00 px | 0.122 px |
| centroid offset from the true projection | - | 0.35 px mean, 0.68 px max |

What each column means:

* The **exact** column is the solver against arithmetic. It returns the camera
  that rendered the scene to machine precision, so a wrong sign, a transposed
  matrix or a mis-scaled homography would show up here as a large number. It is
  a test of the implementation, not a claim about accuracy.
* The **detected** column is the honest simulation of a real frame. The focal
  length lands within 0.42% and the principal point within a third of a pixel.
  k2 is the weakly determined parameter, as it always is from a flat target with
  modest tilt: it moves to 0.138 to absorb what k1 leaves, while k1 itself is
  good to 0.4%. Anything reported to a third decimal place of k2 should be
  distrusted.
* The **centroid offset** is the detector's accuracy, measured against the
  projection the renderer used, not against another detector.

**Placing the tool in the camera frame.** The board sits at a known pose in
robot coordinates and the camera at a known pose relative to it, so a commanded
point on the board can be projected by the true camera and read back by the
recovered one. That composition - and not a projection read back by the same
camera, which returns the starting point exactly and proves nothing - gives the
aiming error the robot would see:

| placement error over four points on the board | |
|---|---|
| mean | 0.162 mm |
| max | 0.308 mm |

For comparison, the published camera-robot calibration on the da Vinci system
reports an RMS point-of-interest error of 2.1 mm and a maximum of 4.3 mm
(Özgüner et al. 2020), with intrinsics from the ROS industrial calibration
package at 0.37 px reprojection error. Those are measured on hardware with an
optical tracker and contact probing; this number is measured against a renderer.
The two are not the same kind of measurement, and the simulation's 0.3 mm says
that the arithmetic is not the bottleneck, not that the real system would reach
0.3 mm.

## Route 2: the same board displayed on a phone or tablet

A screen is flat to within a fraction of a millimetre, its pixel grid is fixed
and it does not depend on a printer's scaling. It is a better target than paper,
and it needs nothing that is not already in the room.

```
python -m robotic_surgery calibrate --pattern /tmp/board.png --ppi 460
```

writes the pattern (8 x 6 squares of 15 mm, a one-square white margin so no
black square touches the screen edge, and a half-square marker in the top-left
margin to show which way up it is). Display it full screen, measure the width of
the whole board once with a ruler, and pass that measurement:

```
python -m robotic_surgery calibrate --route screen \
  --image a.png --image b.png --image c.png \
  --measured-width-mm 121
```

The measured width is what sets millimetres per pixel; the display's reported
resolution and its real pitch rarely agree to better than a percent, and the
measurement costs one ruler reading. Three frames at different tilts are the
minimum, and the code refuses two rather than fitting a guess.

Measured on four rendered frames of a 1240 x 940 display, truth fx = fy = 1050,
principal point 620, 470, k1 = -0.12, k2 = +0.03, board 120 x 90 mm at 300 mm:

| | recovered | error |
|---|---|---|
| fx | 1049.31 | -0.07% |
| fy | 1049.20 | -0.08% |
| principal point | 625.11, 469.18 | +5.1 px, -0.8 px |
| k1 | -0.1167 | -2.8% |
| k2 | +0.0706 | - |
| RMS reprojection | 0.110 px (max 0.363) | |

The principal point moving 5 px is the known weakness of a flat target with
modest tilt: cx and the radial term trade against each other, and the fit prefers
to move cx. More views, and views at larger tilt, constrain it; four frames at
11 to 20 degrees does not. This is why the number is written down rather than
rounded away.

### The display's own pixel grid

A rendered board is flat colour. A screen is thousands of small emitters with
dark gaps between them, and at 260 mm one display pixel covers about a fifth of
a camera pixel - which is exactly the arrangement that produces moiré. So the
same route is run again with the grid in the frame: the scene is sampled three
times per camera pixel, each sample is darkened if it falls in the gap between
emitters (a fill factor of 0.86), and the samples are averaged to one sensor
frame. That is aliasing computed rather than smoothed away.

Three frames at 960 x 720, truth fx 900, k1 -0.18, k2 0.06, display at 272
pixels per 15 mm square:

| | recovered | error |
|---|---|---|
| fx | 903.21 | +0.36% |
| principal point | 480.48, 360.20 | 0.52 px |
| RMS reprojection | 0.088 px | |
| squares found per frame | 19, 24, 22 | of 24 |

With three views the distortion terms are not separately identified (k1 comes
back at -0.14, k2 at -0.59), which is a property of three views rather than of
the grid: the focal length and the principal point, which is what the pose needs
most, stay inside a percent and half a pixel.

**What is still synthetic.** Every frame in this page is rendered, including the
grid frames. No real display has been photographed, and no real camera has been
calibrated. What that leaves unmeasured is everything a real sensor adds: rolling
shutter, automatic exposure and white balance moving between frames, JPEG
compression, and a hand that is not a tripod. The mitigations are in place -
squares of 15 mm are hundreds of pixels across on any phone, the detector erodes
one pixel to break thin bridges, the area gate is tied to the lattice rather than
to a fixed size - but a mitigation that has not met the real failure is an
intention, not a result.

## What still needs hardware

1. **One photograph of the pattern on a screen.** Three frames, a ruler reading
   of the board's width, and the `--route screen` command above. This needs a
   phone and a screen; it does not need a printer, a target sheet or anything
   bought. That single run turns every number in the second table from a render
   into a measurement.
2. **The robot-side check, when there is a robot.** The 0.16 mm placement figure
   is a composition of known transforms. On hardware it becomes a measurement by
   commanding the tool to a marked point and measuring where it arrives, which is
   what Özgüner et al. did with carbon paper and a voltmeter. Nothing in this
   repository can do that step, and no amount of simulation substitutes for it.

## References

Read on 2026-12-22.

* Z. Zhang, "A flexible new technique for camera calibration", *IEEE Transactions
  on Pattern Analysis and Machine Intelligence* 22(11):1330-1334, 2000.
  https://www.microsoft.com/en-us/research/publication/a-flexible-new-technique-for-camera-calibration/
  - the planar method this module implements, including the closed-form step and
  the maximum-likelihood refinement.
* O. Özgüner, T. Shkurti, S. Huang, R. Hao, R. C. Jackson, W. S. Newman,
  M. C. Çavuşoğlu, "Camera-Robot Calibration for the da Vinci Robotic Surgery
  System", *IEEE Transactions on Automation Science and Engineering*
  17(4):2154-2161, 2020. https://pmc.ncbi.nlm.nih.gov/articles/PMC7978174/
  - hand-eye calibration of an endoscopic camera to a dVRK patient-side
  manipulator; a 5 x 7 checkerboard with 15 mm squares for the points of
  interest; intrinsics at 0.37 px reprojection error; resulting RMS positioning
  error 2.1 mm, maximum 4.3 mm. The board geometry here follows theirs.
* H. Ha, Y. Bok, K. Joo, J. Jung, I. So Kweon, "Automatic Camera Calibration
  Using Active Displays of a Virtual Pattern", *Sensors* 17(4):685, 2017.
  https://www.mdpi.com/1424-8220/17/4/685
  - calibration from a pattern displayed on a screen instead of a printed one,
  reporting accuracy comparable to Zhang's standard method; the basis for
  treating a display as a legitimate target rather than a compromise.
* R. C. Jackson, T. Shkurti, et al. and the dVRK community report checkerboard
  use for stereo and workspace calibration on the same platform; see
  "Autonomous pick-and-place using the dVRK", *International Journal of Computer
  Assisted Radiology and Surgery*, 2021,
  https://pmc.ncbi.nlm.nih.gov/articles/PMC8260407/ (checkerboard image pairs
  used to fix the camera pose inside the workspace).

## Reproducing

```
python -m robotic_surgery calibrate --route sim            # the first table
python -m robotic_surgery calibrate --route sim --json     # same, machine readable
python -m unittest tests.surgical.test_camera_calibration  # 12 tests, about 3 s
```

The whole suite still runs: 201 tests, 0 failures, 5 skipped (2026-12-22).
