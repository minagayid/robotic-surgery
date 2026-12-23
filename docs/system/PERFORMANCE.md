# Performance, measured

Numbers from this machine (one core, Python 3.10) unless stated otherwise. Every
entry says what changed, what it cost before and after, and how the "after" was
checked against the "before".

## The 3x3 product in forward kinematics (23 Dec)

`robotic_surgery/surgical/linalg.py: mat_mul`.

A single laparoscopic cholecystectomy case composes about 830,000 3x3 products:
every joint transform multiplies rotation matrices, and the solver calls forward
kinematics 47,000 times per case. The old implementation built nine generator
expressions and called `sum()` nine times per product.

| | Case run (median of 3) | Relative |
| --- | ---: | ---: |
| generator + `sum()` | 5.52 s | 1.00x |
| unrolled product | 2.82 s | 1.96x faster |

The arithmetic is unchanged and in the same order, so the result is bit-identical:
the full case JSON (43 steps, 4,687 supervisor decisions, `max_force_n` 2.8359,
`energy_j` 128.0, `duration_s` 50.948, every phase and every decision status) is
equal field for field before and after. That equality is the condition for calling
this a speed-up rather than a behaviour change, and it is what `tests/` plus the
case output are checked against.

## The safety-decision benchmark

`python -m robotic_surgery benchmark` times the supervisor's decision path in
isolation: p50 3.38 us, p99 6.58 us over 1,000 proposals, all approved, simulation
only. That number is unaffected by the change above - the supervisor is not where
the time goes; kinematics is.

## What this is not

These are host-side reference numbers for a simulation. They say nothing about
hardware latency, real-time behaviour, or a control loop, and no clinical claim
follows from them.
