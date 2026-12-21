# Procedure packs

A pack is the unit of authorized work. It names the specialty, the species, the
anatomy, the intended use, the envelope limits, the instruments, the protected
structures, the tissue, and the ordered phases and steps. The supervisor refuses
any command that the active phase did not authorize.

## Format

```json
{
  "procedure_id": "dental_implant",
  "specialty": "dental",
  "species": "human",
  "autonomy_ceiling": "S2",
  "limits": {"max_tip_force_n": 20.0, "max_energy_w": 0.0, "max_rpm": 1200.0, "max_speed_mps": 0.006},
  "instruments": ["drill_pilot_2", "..."],
  "fixtures": [{"type": "sphere", "id": "nerve", "center": [0.128, 0.0, -0.014], "radius_m": 0.003}],
  "tissue": [{"name": "mandible", "center": [0.135, 0.0, 0.0], "radius_m": 0.02, "stiffness_n_per_m": 600.0}],
  "phases": [
    {"id": "osteotomy", "title": "Sequential osteotomy",
     "allowed_instruments": ["drill_pilot_2", "drill_twist_28"],
     "required_interlocks": ["guide_seated"],
     "steps": [
       {"id": "pilot_drill", "title": "Pilot osteotomy to 8 mm", "kind": "drill",
        "instrument": "drill_pilot_2", "rpm": 800, "force_limit_n": 12,
        "expected": {"depth_from_rcm_mm": 108.0}, "autonomy": "S2"}
     ]}
  ]
}
```

Validation rejects: unknown step kinds, autonomy above the pack ceiling, a step
force/energy/rpm above the procedure limit, an instrument not cleared for the
specialty, a step instrument the pack does not carry, duplicate phases, and any
ceiling above the governed S3.

## Shipped packs

| Pack | Specialty | Species | Phases | Steps | Instruments | Checkpoints |
|---|---|---|---|---|---|---|
| `general_lap_chole` | general | human | 8 | 43 | 7 | 6 |
| `general_lap_appendectomy` | general | human | 7 | 33 | 6 | 4 |
| `general_open_hernia` | general | human | 5 | 29 | 4 | 4 |
| `dental_implant` | dental | human | 5 | 26 | 7 | 3 |
| `dental_extraction_socket` | dental | human | 5 | 23 | 4 | 4 |
| `vet_ovh` | veterinary | canine | 6 | 32 | 7 | 4 |
| `vet_ovh_feline` | veterinary | feline | 6 | 32 | 7 | 4 |
| `vet_dental` | veterinary | canine | 5 | 28 | 5 | 3 |

The open hernia repair exists because every other general pack is a scope in a
body cavity: it exercises the open-instrument path (needle driver, scissors,
grasper) and layered closure. The feline case is the same procedure at 72% of
the canine geometry, which is what tests whether the arm model and envelopes
scale with patient size rather than being tuned for one animal.

Two procedures were deliberately not built. Endodontic access needs files, an
apex locator and a rotary handpiece, none of which the instrument catalogue
models, so a pack would be a list of motions pretending to be endodontics.
Laparoscopic hernia repair (TAPP/TEP) would add mesh fixation and tacking that
the patient model cannot represent. Both are honest gaps, not omissions.

The veterinary dental pack sits between the two specialties: oral access, ultrasonic
scaling, surgical extraction under a mandibular-canal limit, withdrawal and
accounting, on the veterinary arm with fine dental instruments.

Each covers the whole case, not only the therapeutic step: consent and site
checks, team brief, anesthesia acknowledgement, prophylaxis, baseline counts,
access, exposure, the therapeutic work with energy and force limits, protected
structure avoidance, specimen handling, withdrawal of every working instrument,
final counts, and handoff.

## Autonomy

The pack ceiling is checked twice: at load time and on every command. S4 and S5
are refused by the supervisor regardless of the pack, because the governance for
authorized-segment and full-procedure autonomy does not exist yet. The three
packs operate at S1 (checks, confirmations, verification) and S2 (shared control
with continuous supervision), which matches the program charter's initial
product target.

## Checkpoints

A `checkpoint` step requires a named operator confirmation, recorded with the
operator identifier and credential source. In simulation the operator is
`sim-surgeon-01` with credential `simulated-console`; the report says so, and a
real deployment must bind this to authenticated clinician identity.

## Adding a procedure

1. Copy an existing pack and change the metadata.
2. Define tissue bodies and protected fixtures in patient coordinates (metres,
   trocar at the origin, shaft along +x).
3. Write phases from pre-op to handoff; every motion step names an instrument,
   a target tip, a force limit, and an autonomy level.
4. Run `python -m robotic_surgery case --procedure <id> --render out.png` and
   inspect the plan view.
5. Add a test that the pack completes and that its forces stay inside the pack
   limit. A pack that aborts is a pack that is not ready.
