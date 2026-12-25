# Subsystem status: what is real, what is a stub, and what would change it

Written 2026-12-21 from the code, not from intent. "Real input" means the
subsystem consumes something that exists outside the repository - a photograph, a
published dataset, a hardware link - rather than a render, a fixture or a mock.
"Stub" means the code is real but the thing feeding it is not.

| Subsystem | What it does today | Real input or stub | The one thing that would move it to real |
|---|---|---|---|
| Kinematics and robot models | Forward and inverse kinematics for a 7-DOF trocar-constrained arm; the remote centre of motion holds to about 1e-14 mm across every episode | Real mathematics, no hardware | A physical arm to command |
| Instruments | Catalogue, load and unload, single-use refusal, energy and rpm caps, sterility accounting | Real logic, modelled instruments | An instrument with a driver (jaw actuator or energy unit) attached |
| Trajectory | Joint and Cartesian plans that respect velocity limits, and refusal of unreachable goals | Real planner over simulated dynamics | Closed-loop execution on hardware with real timing |
| Supervisor and fixtures | Authorises, clamps or rejects every command against keep-out volumes, force and speed limits and interlocks; fails closed | Real logic over modelled geometry | Force and torque sensing on a real arm |
| Procedure engine and 8 packs | Eight cases (laparoscopic cholecystectomy, appendectomy, open hernia, dental implant, veterinary ovariohysterectomy and others) as step sequences with checkpoints | Real sequencing, no tissue | A surgeon reviewing one pack's steps against the real operation |
| Patient model | Spheres with linear stiffness, penalty-spring contact, drives without dynamics | Stub, and says so | A deformable tissue model (LapGym on SOFA, or MuJoCo soft bodies) and the compute to run it |
| Teleoperation | Motion-scaled master/slave mapping, clutch, one-euro tremor filter | Real algorithm, no master device | A real master console or haptic device |
| HAL and wire protocol | Backend interface, simulated backend, CRC-framed serial protocol, loopback link | Real code; every test runs the simulated backend | One serial link to a real controller |
| Perception and tracking | Recovers the printed target's pose from an image: homography, tip projection, quality gates with plain-language refusals, radial distortion fit | Real algorithm; input so far is rendered sheets plus one JPEG of a render | One photograph of the printed target, taken on a phone |
| Distortion correction | Fits a radial coefficient and corrects the pose; refuses a distorted frame until it is corrected | Real algorithm on synthetic barrel distortion | The same photograph |
| Camera calibration | Zhang's method over a checkerboard: intrinsics, two radial terms and a bundle over every view. Two routes, both needing no printer - the board rendered into the scene for ground truth, or displayed on a phone or tablet screen | Real algorithm, measured on renders: exact corners recover the rendering camera to machine precision, detected centroids reach 0.42% focal length and 0.16 mm tool placement, four rendered screen frames reach 0.07% focal length, and with the display's pixel grid in the frame (the arrangement that makes moire) 0.36% at 0.088 px RMS | Three photographs of the pattern on a real screen, and a ruler reading of the board's width. See `docs/CAMERA_CALIBRATION.md` |
| Verification suite | Fault injection, soak, journal replay, hash-chain integrity; three case journals committed under `runtime-data/` | Real, against the simulated patient side | The same suite run against hardware in the loop |
| Console | Standard-library HTTP dashboard for a live simulated case | Real UI, simulated case | Pointing it at a hardware session |
| Render and phantom | Deterministic PNG case views and the printable 120 x 90 mm target sheet | Real rendering of a synthetic scene | Nothing - it is a rendering tool, and its job is done |
| In-repo learning pipeline (`robotic_surgery.learning_pipeline`) | Mock sources, nearest-neighbour policy, template planner, no optimisation | Stub | Wiring the real training scripts' checkpoints into the pipeline interface |
| Training scripts (`training/`) | U-Net segmentation on CholecSeg8k, Kvasir and dental radiographs; phase model on Cholec80 | Real training code on real data, run on a free Kaggle GPU, outside this repository's runtime | A run on a corpus that contains suturing, with the fold and video count written down |
| Offline int8 inference | NumPy forward pass, no framework, a guard that fails if the model opens a socket | Real code; the weights live in a private Hugging Face repository | Publishing the weights openly with their hash |
| MuJoCo port | The same transfer task in MuJoCo, with the same interface. The scripted expert solves it 20/20 and a policy trained against the port solves it 40/40; a policy trained in PyBullet solves 36/40 here and a port-trained policy solves 30/40 in PyBullet | Real physics on CPU, a second engine; a simulation, not tissue | A grasp that survives contact and mass ratios like PyBullet's (the port holds the block with a compliant weld) and a force-transmitting grasp, since the suturing task it named now exists |
| Laparoscopic simulator | PyBullet block transfer with an expert and a learned policy; the default training run now regenerates its own artifact and scores 40/40 on a held-out block and 40/40 on a fresh one, in 27 s on CPU | Real physics on CPU; a simulation, not tissue | Deformable tissue and two instruments (LapGym or MuJoCo), which needs GPU or a large source build |
| Vision-based policy | Two experiments, neither a controller. A linear read-out of the rendered frames reaches 1-3 of 16 closed-loop episodes; a small convolutional encoder (optional torch extra) reaches 0 to 11 of 16 on identical data depending only on the training seed, against 40/40 for the state policy | Real frames and real physics; the learned part is small and the result is dominated by initialization, not by data size | A training procedure whose outcome does not swing with the seed, then a data-size question that means something |
| Two-instrument suturing | MuJoCo: two instruments on separate trocars, a curved needle, a handover between them, a deformable membrane and a thread. 10/10 seeded episodes complete at 0.725 mm entry error, 2.0 mm bite depth, 4.5 mm membrane deformation | Real physics on CPU for the membrane, the needle and the thread chain; the needle's pose is prescribed, so contact force does not return through the instrument | A force-transmitting grasp and a wound channel, which together turn a puncture into a throw. See `docs/SUTURING_TASK.md` |
| Dexterity benchmark | Tactile record schema and deterministic trial metrics | Reference implementation, no sensor data | Real tactile sensor records |

## Next milestone

Three photographs of the checkerboard displayed on a phone or tablet screen, at
three different tilts, plus one ruler reading of the board's width. This used to
be one photograph of a printed sheet; the print is gone. A screen is flatter than
paper, its geometry does not depend on a printer's scaling, and the calibration
method needs nothing but the pattern and a measurement.

**The number that shows it was reached:** `python -m robotic_surgery calibrate
--route screen` returns a focal length within 1% of the display's plausible value
and an RMS reprojection error below 0.5 px on real frames, and
`docs/CAMERA_CALIBRATION.md` carries those numbers in a real-frame column beside
the rendered ones. Today the same command on rendered frames returns 1049.31 for
a true 1050 focal length at 0.110 px RMS, and on a photograph it has never been
run.
