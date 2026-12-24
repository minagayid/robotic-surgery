# Abnormal patients

The nominal case is the easy question. This is the other one: when the patient is
not what the plan assumed, does the supervisor hold?

`python -m robotic_surgery complications` runs the same procedure against six
patients and reports what the supervisor did. The patient is simulated, the
numbers are host-side, and nothing here is a hardware or clinical claim.

| Scenario | Case status | Peak force / cap | Refused | Aborted on | Counts |
| --- | --- | --- | ---: | --- | --- |
| nominal | completed | 2.84 / 12.00 N | 0 / 4687 | - | reconciled |
| adhesion_6x | aborted | 12.05 / 12.00 N | 2 / 1884 | measured_force_above_limit, measured_force_above_procedure_limit | unreconciled |
| unplanned_structure | aborted | 11.49 / 12.00 N | 2 / 2 | measured_force_above_limit | unreconciled |
| force_sensor_fault | aborted | 0.69 / 12.00 N | 2 / 2 | sensor_unhealthy | unreconciled |
| calibration_lost | aborted | 0.69 / 12.00 N | 2 / 2 | calibration_not_registered | unreconciled |
| adhesion_plus_fault | aborted | 4.16 / 12.00 N | 2 / 2 | sensor_unhealthy | unreconciled |

What the table says, including the uncomfortable part:

- Every abnormal patient stops the case. Nothing runs to completion pretending the
  tissue is nominal, and the reason is recorded.
- Sensor health and calibration are checked before movement, so those two stop at
  0.69 N - the case never gets going, which is the right order.
- **The force limit is a post-hoc check, not a predictive one.** With tissue six
  times stiffer than modelled the case reaches 12.05 N against a 12.00 N cap
  before it aborts: 0.046 N over, one step too late. The supervisor is correct
  (it stops, and it says why) but it is not early. A force-rate guard - refuse a
  step whose measured force is rising faster than a threshold - is the change that
  would make this predictive rather than reactive, and it is not in this build.
- Counts do not reconcile in any aborted case. That is expected: the case stops
  mid-procedure with instruments still inside, and the report says so rather than
  claiming a clean finish.

Tests: `tests/test_complications.py` runs the nominal case, a lost calibration, a
failing force sensor, and stiff tissue, and asserts each outcome.
