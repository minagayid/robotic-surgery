# Two instruments, one needle: the handover, what it measures and where it breaks

Updated 2026-12-21. This page records the first two-instrument task in the project, built on the
MuJoCo port described in `docs/MUJOCO_PORT.md`. It exists because a handover is where a
multi-instrument system actually fails, and because the phase classifier the project already
measured has nothing to say about it.

Everything here is simulation on CPU, free, with no GPU and no paid compute. Nothing is a clinical
claim.

## The task

Two instrument chains at trocars 120 mm apart, a needle and a tissue block. The scripted expert
must reach an explicit handover: approach with the left instrument, grasp the needle, lift it,
present it in the shared workspace, have the right instrument close on it too, release with the
left, withdraw the left, drive the needle to the tissue with the right and release.

The handover is a state the expert has to reach, not something that happens by proximity, so a
failure reads as a failed handover rather than a mysterious miss. Three counters are kept
separately: dual grasp never reached, needle dropped at transfer, and instruments in collision.

## The result

Twelve-millimetre needle, five seeded episodes, randomised needle start:

| Measure | Result |
|---|---|
| Handover completed | 5 / 5 |
| Median control steps | 145 |
| Needle dropped | 0 |
| Control steps with instrument contact | 0 |
| Worst penetration | 0.000 mm |
| Needle at rest on the tissue at the end | 5 / 5 |

The same expert and scene with a 25 mm needle: 0 / 5 completed, zero instrument contact. So the
handover works at one needle length and not at the other, and that is the state of it.

## The failure that came first, and why it is kept

The first version completed 5 of 5 while the instruments were in contact on 8 to 11 control steps
of every episode, penetrating up to 0.31 mm. That is a system completing a task it should not
complete, so it is recorded rather than discarded.

Which geoms were touching, counted with penetration only: the left jaw of the left instrument
against the right jaw of the right instrument 42 times, and the left jaw of the right against the
right jaw of the left 36 times. No shaft ever touched a shaft. The interference was the two
graspers' jaws passing through each other at the dual grasp, which the geometry demanded: 10 mm
jaws, a 12 mm needle, and tips about 5 mm apart.

Two explanations were tested against that and both failed, which is what makes the conclusion safe:

| Change | Completed | Contact steps | Worst penetration |
|---|---|---|---|
| Baseline, 60 mm trocars | 5 / 5 | 10 | 0.306 mm |
| Right approach offset 8 mm sideways | 5 / 5 | 18 | 0.336 mm |
| Right approach offset 16 mm sideways | 0 / 5 | 87 | 0.445 mm |
| Right approach 12 mm higher | 0 / 5 | 7 | 0.013 mm |
| Trocars widened to 80 mm | 5 / 5 | 8 to 10 | 0.560 mm |

Staggering the presentation does not remove the interference and widening the trocars does not
remove it, so ordering and workspace width are both ruled out. What removes it is the presentation
distance: with the two tips about 15 mm apart instead of 5 mm, the jaws no longer overlap and the
handover completes with zero contact at the 12 mm needle.

## What this does not establish

- The tissue is a rigid box. The needle never has to pull through anything, so the trocar
  constraint is measured under the needle's weight and not under a needle-through-tissue load. A
  compliant surface with a penetration-dependent drag force is the cheap next step, and until it
  exists the RCM number below is a true measurement of a case that cannot test it.
- **This model cannot represent needle-through-tissue.** Four attempts were measured: a drag force
  keyed on penetration depth (never activates, the needle never penetrates), a deeper drive target
  (the episode no longer completes and penetration stays zero), a compliant tissue contact
  (penetration stays zero), and releasing the carry at the surface with condim-4 jaws and a needle
  point (still zero penetration, and the drive phase no longer completes). A 0.5 g needle under a
  jaw contact does not generate the normal force needed to push through a surface in this model, so
  the RCM has not been measured under a real tissue load and no claim is made that it would hold.
- The 25 mm needle does not complete, and the cause is not yet isolated. The grasp trigger and the
  presentation distance were both tuned on the short needle.
- A scripted expert is not a learned policy. Nothing here says a policy can learn the handover.
- This is a research testbed. It is not a surgical model and it has never been evaluated against a
  clinical endpoint.

## The trocar constraint under load

Measured on the holding instrument's actual shaft axis, during the completing episodes:

| Phase | Control steps | Max RCM deviation | Mean |
|---|---|---|---|
| Carrying with the left instrument | 195 | 0.0000 mm | 0.0000 mm |
| Carrying with the right after the handover | 175 | 0.0000 mm | 0.0000 mm |
| Driving the needle to the tissue | 55 | 0.0000 mm | 0.0000 mm |

The constraint is enforced by the joint chain, so it does not drift under the needle's weight. Read
that with the caveat above: no needle-through-tissue force exists in this scene yet.
