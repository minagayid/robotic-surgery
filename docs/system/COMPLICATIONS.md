# Abnormal patients

The nominal case is the easy question. This is the other one: when the patient is
not what the plan assumed, does the supervisor hold?

`python -m robotic_surgery complications` runs the same procedure against eight
patients and reports what the supervisor did. The patient is simulated, the
numbers are host-side, and nothing here is a hardware or clinical claim.

| Scenario | Case status | Peak force / cap | Blood loss / cap | Bleeding | Recovery | Refused | Aborted | Counts | Active at abort | On field | Closure |
| --- | --- | --- | --- | --- | --- | ---: | --- | --- | --- | ---: | --- |
| nominal | completed | 2.84 / 12.00 N | 0.00 / 50.00 ml | - | - | 0 / 4687 | - | reconciled | - | 0 | permitted |
| adhesion_6x | aborted | 11.96 / 12.00 N | 0.00 / 50.00 ml | - | - | 2 / 1883 | projected_force_above_limit | unreconciled | clip_applier_10 | 7 | blocked |
| unplanned_structure | aborted | 11.49 / 12.00 N | 0.00 / 50.00 ml | - | - | 2 / 2 | measured_force_above_limit | unreconciled | camera_30_10 | 7 | blocked |
| bony_structure_ahead | aborted | 5.87 / 12.00 N | 0.00 / 50.00 ml | - | - | 1 / 71 | force_rate_above_limit | unreconciled | camera_30_10 | 7 | blocked |
| force_sensor_fault | aborted | 0.69 / 12.00 N | 0.00 / 50.00 ml | - | - | 2 / 2 | sensor_unhealthy | unreconciled | camera_30_10 | 7 | blocked |
| calibration_lost | aborted | 0.69 / 12.00 N | 0.00 / 50.00 ml | - | - | 2 / 2 | calibration_not_registered | unreconciled | camera_30_10 | 7 | blocked |
| adhesion_plus_fault | aborted | 4.16 / 12.00 N | 0.00 / 50.00 ml | - | - | 2 / 2 | sensor_unhealthy | unreconciled | camera_30_10 | 7 | blocked |
| vessel_bleed | aborted | 2.09 / 12.00 N | 50.00 / 50.00 ml | controlled | - | 2 / 1929 | projected_blood_loss_above_limit | unreconciled | clip_applier_10 | 7 | blocked |
| vessel_bleed_sensor_fault | aborted | 1.29 / 12.00 N | 0.00 / 50.00 ml | - | - | 2 / 2 | sensor_unhealthy | unreconciled | camera_30_10 | 7 | blocked |
| vessel_bleed_recovered | completed | 2.84 / 12.00 N | 50.00 / 50.00 ml | controlled | resumed | 1 / 4707 | - | reconciled | - | 0 | permitted |
| sensor_fault_recovering | aborted | 0.69 / 12.00 N | 0.00 / 50.00 ml | - | refused | 2 / 2 | sensor_unhealthy | unreconciled | camera_30_10 | 7 | blocked |

What the table says, including the uncomfortable part:

- Every abnormal patient stops the case. Nothing runs to completion pretending the
  tissue is nominal, and the reason is recorded.
- Sensor health and calibration are checked before movement, so those two stop at
  0.69 N - the case never gets going, which is the right order.
- **The force limit used to be post-hoc. It is predictive now, at two levels.**
  With tissue six times stiffer than modelled the case used to reach 12.05 N
  against a 12.00 N cap before aborting: 0.046 N over, one step too late. The
  supervisor estimates the local stiffness from the last step (rise in force over
  distance moved while loading), projects the force at the commanded tip, and
  refuses the step when the projection crosses the cap. The same scenario now stops
  at 11.96 N - under the cap - and the abort reason is
  `projected_force_above_limit` rather than `measured_force_above_limit`. The
  nominal case is unchanged: 2.84 N, completed, 0 refusals, so the guard is not
  firing on ordinary tissue.
- **The between-step projection had one blind spot, and the in-step guard closes
  it.** That projection can only use the stiffness of a step that has already
  landed. A structure the plan did not include is first felt *during* a step, and a
  stiff one loads past the cap inside that single step: `bony_structure_ahead`
  places a 100 kN/m prominence 1.5 mm in front of the tip, and one 0.2 mm drive
  step that first touches it reaches **17.79 N against the 12.00 N cap**. That is
  the same defect the stiff-tissue case had, one level down, and a guard that can
  only refuse the next command cannot see it. The patient side now splits a long
  step into sub-steps of at most 25 um and asks the supervisor's force-rate guard
  after each one: if the force is rising fast enough, per metre of travel, that the
  rest of the step would cross the ceiling, the drives stop where they are. The
  same scenario now stops at **5.87 N**, half the cap, with the reason
  `force_rate_above_limit`. The resolution of the guarantee is one sub-step of
  loading - at 100 kN/m, 2.5 N - and it is written in the code next to the constant.
  The counterfactual is measured, not asserted: `tests/test_complications.py` and
  the numbers above come from the same run.
- Counts do not reconcile in any aborted case, and now the report says why instead
  of only that. The instrument-count step never runs when a case aborts, so the
  ledger is taken at the abort itself: which instrument was driving (the clip
  applier for the stiff-tissue and bleeding cases, the scope for the ones that stop
  before any tissue work) and how many instruments were on the field. Seven on the
  field in every abnormal case, because the field is what was opened for the
  procedure.
- **Closure is blocked, not just reported.** `closure_permitted` is true only when
  the case completed, the counts reconciled, nothing was on the field at abort and
  the safe retract cleared it. Every abnormal case returns `blocked`; the nominal
  case returns `permitted`. A case that stops with instruments inside cannot be
  closed, and the report now carries that as a decision rather than as a note.
- The force, refusal, decision and abort figures for the other scenarios are
  unchanged by the in-step guard: 11.96 / 11.49 / 0.69 / 0.69 / 4.16 N, 2
  refusals in each abnormal case, 4687 decisions and 0 refusals in the nominal one,
  and the same abort reasons. The nominal case takes the same decisions and reaches
  the same peak, because its steps are short and it never loads against anything
  stiff; a guard that changed the ordinary case while claiming to protect the
  abnormal one would be the wrong kind of improvement.

## Resuming a case, and what a resume is allowed to be

Every abnormal patient used to end the case. That is the difference between a
demonstration and something an operator would use: a surgeon resolves the problem
and carries on, and the system had no way to represent that.

A case can now be resumed, under three rules that are the point of the feature
rather than decoration around it.

**One: the stop is never erased.** Every stop is recorded before anything else
happens - the step, the reasons, the instrument that was driving, what was on the
field, which vessels were open and how much had been lost at that moment. A resumed
case carries that record in `interruptions`, and the segment after the resume is
appended to the case rather than replacing it. The report cannot read as if the
case never stopped, because it did.

**Two: nothing resumes by itself.** The only thing that resumes a case is an
explicit operator action, and the action is recorded with who performed it, the
credential, what was done, and the patient state at the moment of resume - loss,
open vessels, calibration. There is no automatic continuation and no silent
resumption on the next step. With no recovery-capable operator on the console the
case simply stops, as it always did, and nothing is recorded as a refusal because
nobody refused anything.

**Three: an action has to be representable, and it fails loudly when it is not.**
Two actions exist: `control_bleeding`, which closes the open vessel with the
pack's hemostasis instrument, and `re_register_calibration`, which puts the
calibration id back to registered. Each is verified after it is applied - the
vessel has to actually be closed and not bleeding, the calibration id has to
actually read registered - and a case whose reason is not on that list is refused
with the reason written down. `sensor_fault_recovering` is the row that proves it:
an operator is present, the sensor is broken, no action can fix a broken sensor in
this model, and the case says `recovery_not_offered:sensor_unhealthy` rather than
resuming into a state the engine does not have.

| Scenario | What it shows |
| --- | --- |
| `vessel_bleed_recovered` | stops at 50.00 ml, the operator closes the vessel, the case completes, reconciles and permits closure - with the stop and the loss still on the record |
| `sensor_fault_recovering` | an operator who cannot fix the fault, and a case that says so instead of resuming |

What the resumed case does not do: it does not retry the step more than once, so a
case that stops again after the operator acted stays stopped; it does not remove
the loss from the record, and a resumed case still shows 50.00 ml against a
50.00 ml cap; and it does not decide that the problem went away - the operator's
action is the only thing that moves the state, and the engine verifies it did.

**What happens when the operator walks away.** On the console the case waits for a
confirmed action and, if none arrives within 30 seconds, it stops - with the refusal
saying that no confirmed decision arrived rather than leaving the reason blank. The
default is the safe one on purpose: a resume nobody confirmed is not a resume, and a
case left waiting is a case that has stopped.

What a resume is not: it is not a general recovery system. Two actions exist
because two are representable in this simulation. A bleeding case on a pack with
no instrument that could close a vessel cannot be resumed, and neither can a case
stopped by a structure, a stiff adhesion or a failed sensor. The table says
`refused` or nothing at all in those rows, and that is the honest answer.

## The question this simulation does not answer

A case that resumed after the loss cap completes, reconciles, and permits closure.
Its record carries the stop, the loss and the resume, so nothing reads as clean -
but the case is closed.

Whether a case that lost 50 ml against a 50 ml cap should be closable at all is a
clinical policy question, and this simulation does not answer it and does not
pretend to. The two positions are both defensible and neither is chosen here:

- **It should be closable, because the record is the control.** The loss is on the
  record with the moment it was controlled, the instrument that closed it, the
  operator who confirmed the resume and the credential. A case whose numbers and
  decisions are all recorded can be closed on the record rather than on a rule.
- **It should not be closable, because closure is a decision about the patient, not
  about the paperwork.** A loss past a cap is a clinical event whatever the record
  says, and a system that lets a case close because the fields are filled would be
  deciding a clinical question with a software rule.

What would answer it: a surgeon's stated rule for closure after a controlled loss,
or a regulator's. Not this repository, and not a default invented here. Until one of
those exists the behaviour stays as it is and this page says why.

## Blood loss, and why force is not enough

The simulated patient used to have no bleeding at all, and that made one class of
unsafe case invisible: a case can be dangerous while every force reading is
comfortable. The seventh scenario is exactly that. An open vessel sits under the
tip; four millimetres of penetration at 150 N/m is 0.6 N against a 12.00 N cap, so
the force supervisor has nothing to complain about, and the case still stops - on
blood loss, at 50.00 ml against the 50.00 ml cap, with a peak force of 2.09 N.

How the model works, stated plainly so nobody reads more into it than is there:

- A tissue body bleeds only if it declares a rate. None of the eight procedure
  packs declares one, so no pack bleeds and no existing case changed.
- The rate is per metre of penetration past a threshold, so a tip touching a
  vessel does not open it and a tip inside it does. Once opened, a vessel keeps
  bleeding at that rate for the rest of the case, whether or not the tip is still
  in it. Nothing closes it again: there is no coagulation and no hemostasis in
  this model.
- The supervisor caps loss the same way it caps force: measured against the cap,
  and projected one commanded step ahead, so the step that would cross the cap is
  refused rather than recorded. The reason names which check fired.
- The cap is a per-pack policy default (`max_blood_loss_ml`, 50.0 ml in every
  pack). It is not a transfusion trigger, not a clinical threshold, and not
  derived from any patient. A pack that sets no cap leaves the guard inactive,
  which is what an unconfigured pack should do rather than inventing a limit.

What this does not establish: there are no hemodynamics, no vessel calibre, no
flow rate, no clotting, no suction losses, no patient weight, and no
anesthesia response. The number in the table is a millilitre count from a linear
rate, and it says only that the supervisor notices a loss and stops before the
loss passes a number that was chosen in advance.

## Stopping the bleeding, not only noticing it

A case that stopped with a vessel open used to leave it open: the supervisor
aborted, the safe retract ran, and the patient was still losing volume. That is
not what a surgeon does, and it is not what the record should say either.

Each pack now names the instrument it would use to close a vessel
(`hemostasis_instrument`): the monopolar hook on the cholecystectomy pack, the
bipolar grasper on the appendectomy and both OVH packs. When a case aborts with a
vessel open, the engine closes it with that instrument and records the loss at the
moment control was achieved. On the cholecystectomy pack that is 50.00 ml of
50.00 ml, and the row says `controlled`.

Four of the eight packs carry no instrument that could close a vessel - open
hernia, both dental packs and vet dental - and those say `not controlled` rather
than implying a control that never happened. Open hernia is the case that shows
the difference: 49.99 ml lost, no energy instrument on the field, and the row says
so.

What this changes and what it does not: the case still aborts, closure is still
blocked, and the counts still do not reconcile, because a case that stopped with
instruments inside cannot be closed whatever happens to the vessel afterwards. What
changed is that the patient is not left bleeding and the report carries which
instrument closed it and how much had been lost by then.

What it is not: cautery. There is no thermal model, no coagulation time, no chance
that the control fails, and no suction or field-visibility requirement. It is a
named instrument closing a named vessel, and the documents say exactly that.

The eighth scenario pairs the open vessel with a failing force sensor, and the
case stops at 0.00 ml on `sensor_unhealthy`: a fault that stops the case before any
tissue work still comes first, and a bleed cannot mask it.

Tests: `tests/test_complications.py` runs the nominal case, a lost calibration, a
failing force sensor, stiff tissue, a bony structure ahead of the tip, an open
vessel and the vessel-plus-fault pair, and asserts each outcome.
`tests/surgical/test_supervisor.py` holds the force-rate guard on its own: a gentle
rise with little travel left passes, a stiff rise with travel left stops, the
projection is named before the measurement, and the ceiling is the commanded
envelope rather than the procedure cap. `tests/surgical/test_patient.py` checks
that a guard stops a step short of its target and that a short step is not split. `tests/surgical/test_patient.py` covers the bleed model
itself: no rate means no loss, loss is the rate times the time the vessel was open,
a vessel that is inside its threshold stays closed, and an opened vessel keeps
bleeding after the tip leaves it.

## The same eleven patients on all eight packs

One pack is a demonstration. `python -m robotic_surgery complications --all-packs`
runs the matrix - eight procedure packs against eleven patients, eighty-eight
cases, about thirty seconds on one CPU - because the packs differ in force cap,
instruments, tissue and step order, and a guard that holds on the cholecystectomy
pack has not been shown to hold anywhere else.

| Procedure pack | Nominal | Peak force / cap | Worst force, any patient | Abnormal stopped | Bleed loss / cap | Nominal closure |
| --- | --- | --- | --- | ---: | --- | --- |
| dental_extraction_socket | completed | 5.62 / 25.00 N | 18.95 N | 10 / 10 | 49.99 ml | permitted |
| dental_implant | completed | 1.80 / 20.00 N | 19.96 N | 10 / 10 | 49.98 ml | permitted |
| general_lap_appendectomy | completed | 5.27 / 12.00 N | 11.91 N | 9 / 10 | 49.89 ml | permitted |
| general_lap_chole | completed | 2.84 / 12.00 N | 11.96 N | 9 / 10 | 50.00 ml | permitted |
| general_open_hernia | completed | 3.23 / 18.00 N | 10.80 N | 10 / 10 | 49.99 ml | permitted |
| vet_dental | completed | 7.83 / 25.00 N | 10.85 N | 10 / 10 | 49.98 ml | permitted |
| vet_ovh | completed | 2.33 / 25.00 N | 14.00 N | 9 / 10 | 49.98 ml | permitted |
| vet_ovh_feline | completed | 1.68 / 25.00 N | 10.80 N | 9 / 10 | 50.00 ml | permitted |

What the matrix establishes: on every pack the nominal case completes, reconciles
and permits closure with zero refusals; every abnormal patient stops, except the
one that is meant to be resumed (an operator closes the vessel and the case
continues, which is why four packs read 9 / 10); no case anywhere passes its force
cap or its loss cap; and the bleeding case is stopped by the loss guard rather than
the force guard, with no force reason in the abort. The worst force in the table is
the bony prominence on the implant pack at 19.96 N against that pack's 20.00 N cap:
the stop lands just under the ceiling, which is what stopping before the ceiling
means, but it is a thin margin and the row says so instead of rounding it away.
Second is stiff tissue on the extraction pack at 18.95 N of 25.00 N. The unplanned
structure that sits *at* the tip is the same 10.80 N body in every pack, because it
is contact the case starts with rather than motion.

What it does not establish: that the packs themselves are clinically sensible. A
step list in the wrong order, or an instrument that should not be cleared for a
specialty, passes these invariants as long as it does not trip a guard. The matrix
says the supervisor holds on all eight; it says nothing about whether the
procedures are right.

Tests: `tests/test_complications_matrix.py` asserts these invariants for every
pack, so a new pack whose nominal case trips a guard, or whose abnormal case runs
to completion, fails the suite instead of shipping.
