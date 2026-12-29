# Robotic Surgery

[Run the simulation](#run-locally) · [Trace the workflow](#implemented-flow) · [Read safety limits](#engineering-and-safety-boundaries)

An offline research codebase combining a deterministic host-side safety
reference, robotics mechanics calculations, and an absorbed mock-first video
learning pipeline.

![Robotic Surgery quick reference showing how to review a simulated case](docs/previews/quick-reference.jpg)

*Quick reference · Save [the interactive guide](docs/previews/guide.html) and open it locally to copy the example. Follow the setup steps below first.*

## Inspect a simulated run

```mermaid
flowchart LR
    A["Offline demo"] --> B["Simulation"] --> C["JSON output"]
    A --> D["Test results"]
    style A fill:#16324f,stroke:#16324f,color:#fff
    style C fill:#d1fae5,stroke:#0f766e,color:#134e4a
```

After setup, run `python -m robotic_surgery demo --json`. Compare the output with the local test expectations. Keep the example offline and disconnected from equipment. The results describe a simulation only.

> Scope: research and simulation only. This repository has no hardware driver,
> real-time guarantee, validated surgical workflow, or clinical-use approval.

## The operating system layer

`robotic_surgery/surgical/` turns the reference runtime into a complete,
runnable surgical-robot system: a 7-DOF trocar-constrained arm model with inverse
kinematics, instruments with life and energy control, trajectory planning with
virtual fixtures, a procedure-aware supervisor with an autonomy ceiling, three
specialty procedure packs, a simulated patient side, teleoperation, a framed
hardware protocol, a fault/soak/replay verification suite, a console dashboard,
and a dependency-free PNG renderer.

```bash
python -m robotic_surgery procedures
python -m robotic_surgery case --procedure dental_implant --render /tmp/case.png
python -m robotic_surgery verify --soak-minutes 5 --out /tmp/verification.json
python -m robotic_surgery console --port 8765
```

Eight complete cases run end to end: laparoscopic cholecystectomy (43 steps),
laparoscopic appendectomy (33), open inguinal hernia repair (28), guided dental
implant placement (26), extraction with socket preservation (23), canine
ovariohysterectomy (32), feline ovariohysterectomy (32), and canine dental
scaling and extraction (28). Each covers pre-operative checks, access, therapy
under force and energy envelopes, withdrawal of every working instrument,
accounting, closure, and handoff.

> The patient is simulated. There is no hardware driver in use, no real-time
> guarantee, and no clinical evidence. See [architecture](docs/system/ARCHITECTURE.md),
> [safety case](docs/system/SAFETY_CASE.md), [hardware reference](docs/system/HARDWARE.md),
> and [validation status](docs/system/VALIDATION.md).

## Run locally

Python 3.10 or newer is required. Install runtime dependencies from
`requirements.txt`; the core simulator uses the standard library, while the
learning pipeline uses NumPy and PyYAML.

```powershell
python -m pip install -r requirements.txt
python -m pip install -e ".[dev]"
python -m pytest -ra
python -m robotic_surgery demo --json
python -m robotic_surgery five-heart-demo --json
python -m robotic_surgery benchmark --iterations 1000
python -m robotic_surgery mechanics-demo --force-n 0 10 --json
python -m robotic_surgery learning sources
python -m robotic_surgery learning run --limit 2
```

Use `pytest`, not `unittest discover`. Part of the suite is written as plain
functions and as classes that do not subclass `TestCase`, and `unittest` does not
collect those: `unittest discover` reports 280 tests where `pytest` reports 345.

Every push runs the same suite in GitHub Actions (`.github/workflows/tests.yml`),
which prints how many tests ran, how many were skipped, and how many are expected
failures, writes that to the run's summary page, and uploads the raw output as an
artefact on the commit. Green there means every test that ran passed; skipped and
expected-failure tests are counted separately and are not passes.

The data/learning pipeline can also be started from Python via
`robotic_surgery.learning_pipeline.Pipeline`. The default source adapters return
mock references and synthetic frames; they do not read video files or contact
platform APIs. A passing run checks interfaces and pipeline plumbing; it does
not establish task competence, license clearance, or physical safety.

## Implemented flow

```text
mock source references and synthetic frames
    -> mock provenance labels and label-only gate
    -> synthetic sampling, quality/privacy fixtures, mock feature extraction
    -> weak human-to-robot pose retargeting
    -> mock representation/policy training and task planning
    -> simple randomized kinematic simulation
    -> dataset feedback and versioning

typed motion proposal + robot/sensor state
    -> deterministic source/time/calibration/limit checks
    -> four-group simulation gate + spatial evidence gate
    -> simulated execution and append-only event journal
```

The mechanics helper calculates idealized static moments and planar two-link
Jacobian loads. Those results are analysis outputs; they do not enter the motion
runtime or choose motor commands.

## Engineering and safety boundaries

- Human video retargeting produces weak pseudo-demonstrations. It contains no
  robot joint truth, calibrated force data, validated contact response, or
  procedure-specific clinical evidence.
- The built-in simulation is a goal-reaching kinematic toy model, not a
  physics-validated simulator. Its scores are useful only for checking program
  flow.
- The host motion runtime can exercise deterministic gates. It does not connect
  to actuators, surgical instruments, patients, animals, or real-time safety
  hardware.
- Force/torque analysis in the mechanics helper assumes a rigid planar two-link
  arm and a known external force. It omits gravity, inertia, friction, compliance,
  backlash, contact uncertainty, singularity handling, structural stress,
  thermal limits, and actuator dynamics.
- Medical robot requirements need a device-specific risk process, independent
  safety hardware, verified manufacturing and reprocessing controls, and the
  required clinical and regulatory evidence. Industrial robot standards do not
  by themselves establish medical-device compliance.

The pipeline CLI's source listing names mock adapter types; it does not imply
those external sources are contacted or that their rights are checked. See the
[learning pipeline boundary](docs/learning-pipeline/architecture.md) for detail.

See [engineering foundations](docs/ENGINEERING_FOUNDATIONS.md),
[implemented boundary](docs/IMPLEMENTATION.md),
[surgical program charter](SURGICAL_PROGRAM.md),
[dataset catalog](docs/DATASET_CATALOG.md),
[phase separation, and why 0.62 stands](docs/PHASE_SEPARATION.md), and
[surgical operations](docs/surgical/OPERATIONS.md). Third-party license notices
for absorbed code are in [LICENSES](LICENSES/MIT-LICENSE.txt).

## Tactile data and dexterity benchmark (research draft)

The experimental `robotic_surgery.dexterity_benchmark` module defines a versioned
SI-unit tactile record, provenance-linked benchmark trials, and deterministic
summary metrics. It is an early interoperability scaffold only: it does not
connect to sensors or robot hardware, validate calibration, or establish safe
force limits. See [the benchmark specification](docs/DEXTERITY_BENCHMARK.md)
and its tests.

Funding-call preparation notes are maintained in [funding/](funding/). They are
internal readiness assessments, not proof of eligibility or submitted
applications. The ARIA draft has unconfirmed partners, test sites and budget;
the DARPA review identifies physical qualification evidence that is not
currently present.

## Related project

RobotX and its spatial 4D feature-branch snapshot are preserved under [`related-projects/`](related-projects/). See the [project index](CONSOLIDATED_PROJECTS.md).

## Agent evaluation roadmap

See [evaluation contracts and evidence gates](docs/evaluation-roadmap.md) and [Agent Eval Lab](https://github.com/minagayid/agent-eval-lab).

## Simulation platform trial (Nov 2026)

A free-only trial of NVIDIA Isaac Sim in the cloud, what ran instead, and the
roadmap for physics simulation backends (MuJoCo now, Isaac Sim when RTX
access exists) is documented in
[docs/SIMULATION_PLATFORMS.md](docs/SIMULATION_PLATFORMS.md), with a runnable
free example in
[examples/mujoco_two_link_demo.py](examples/mujoco_two_link_demo.py).

## Simulated laparoscopic task

`sim/laparoscopic/` holds a PyBullet block-transfer environment with a
trocar-mounted instrument, a scripted expert, an imitation-learned policy and
a recorded run, all on CPU with no GPU. Results and the honest list of what is
simplified are in `sim/laparoscopic/README.md`; the platform survey behind the
choice of PyBullet is in `docs/LAPAROSCOPIC_SIM.md`.
`docs/WHAT_THE_SIMULATION_PROVES.md` states plainly what the simulation proves
and what it does not.
