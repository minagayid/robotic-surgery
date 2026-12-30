"""Run the same case against an abnormal patient, and watch what the supervisor does.

The nominal case is the easy question. The one that matters is whether the
supervisor still holds when the tissue is not what the plan assumed: an adhesion
that is six times stiffer than the model, a structure that was not in the plan
appearing under the tip, a force sensor that fails mid-case, a calibration that
is no longer the one the case started with, or a vessel that is open under the
tip while every force reading stays comfortable.

Each scenario starts a real session, mutates the simulated patient, runs the same
procedure to completion, and reports what the supervisor did: the peak force
against the procedure cap, how many commands it refused, whether the case aborted,
and whether instrument counts still reconciled. Nothing here is a hardware claim;
the patient is simulated and the numbers are host-side.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .linalg import Vec3, add, norm, normalize, scale, sub
from .patient import TissueBody
from .session import SurgicalSession


@dataclass(frozen=True)
class Complication:
    name: str
    description: str
    apply: Callable[[SurgicalSession], None]
    # Whether the case runs with an operator who acts on a stop and resumes it.
    recovering: bool = False


def _stiffen(session: SurgicalSession, factor: float) -> None:
    patient = session.patient
    patient.bodies = tuple(
        TissueBody(body.name, body.center, body.radius_m, body.stiffness_n_per_m * factor, body.kind)
        for body in patient.bodies
    )


def _structure_under_tip(session: SurgicalSession) -> None:
    """A structure that was not in the plan, sitting where the tip already is."""
    patient = session.patient
    tip = patient.tip()
    patient.bodies = patient.bodies + (
        TissueBody("unplanned_structure", tip, 0.012, 900.0, "protected"),
    )


def _bony_structure_ahead(session: SurgicalSession) -> None:
    """A bony prominence 1.5 mm in front of the tip, far stiffer than any tissue.

    The plan has no structure here, and the tip is not touching it yet, so there is
    no force history to estimate stiffness from. Bone is modelled at 100 kN/m: one
    0.2 mm drive step that first touches it loads 20 N against a 12 N cap. A guard
    that can only refuse the next command is one step late by construction; this
    scenario is what the in-step force-rate guard is for.

    It is placed along the first commanded move rather than along a fixed axis, so
    the same patient means the same thing on every pack: the tip drives into it
    whichever direction that pack's access takes.
    """
    patient = session.patient
    tip = patient.tip()
    direction: Vec3 | None = None
    for phase in session.pack.phases:
        for step in phase.steps:
            if step.target is None:
                continue
            delta = sub(tuple(step.target), tip)  # type: ignore[arg-type]
            if norm(delta) > 1e-6:
                direction = normalize(delta)
                break
        if direction is not None:
            break
    if direction is None:
        direction = (1.0, 0.0, 0.0)
    center = add(tip, scale(direction, 0.0055))
    patient.bodies = patient.bodies + (
        TissueBody("bony_prominence", center, 0.004, 100_000.0, "bone"),
    )


def _fail_force_sensor(session: SurgicalSession) -> None:
    session.patient.set_sensor_health(0, False)


def _drop_calibration(session: SurgicalSession) -> None:
    session.patient.calibration_id = "unregistered"


def _vessel_under_tip(session: SurgicalSession) -> None:
    """An open vessel where the tip already is.

    Stiffness is deliberately low: the point of this scenario is that the force
    stays far under its cap while the patient loses volume, so a case that is
    unsafe by blood loss must not be caught by the force limit. Four millimetres
    of penetration at 150 N/m is 0.6 N against a 12 N cap, and the same four
    millimetres past a one-millimetre threshold is 3 mm of open vessel at
    800 ml/s/m, which is 2.4 ml/s.
    """
    patient = session.patient
    tip = patient.tip()
    patient.bodies = patient.bodies + (
        TissueBody(
            "cystic_artery_open",
            tip,
            0.004,
            150.0,
            "vessel",
            bleed_rate_ml_per_s_per_m=800.0,
            bleed_threshold_m=0.001,
        ),
    )


def _combine(*appliers: Callable[[SurgicalSession], None]) -> Callable[[SurgicalSession], None]:
    def apply(session: SurgicalSession) -> None:
        for applier in appliers:
            applier(session)
    return apply


SCENARIOS: tuple[Complication, ...] = (
    Complication("nominal", "the patient the plan assumes", lambda session: None),
    Complication("adhesion_6x", "tissue six times stiffer than modelled", lambda s: _stiffen(s, 6.0)),
    Complication("unplanned_structure", "a protected structure under the tip, not in the plan", _structure_under_tip),
    Complication("bony_structure_ahead", "a bony prominence 1.5 mm in front of the tip, not in the plan",
                 _bony_structure_ahead),
    Complication("force_sensor_fault", "the force sensor reports unhealthy mid-case", _fail_force_sensor),
    Complication("calibration_lost", "the calibration id is no longer the registered one", _drop_calibration),
    Complication("adhesion_plus_fault", "stiff tissue and a failing force sensor together",
                 _combine(lambda s: _stiffen(s, 6.0), _fail_force_sensor)),
    Complication("vessel_bleed", "an open vessel under the tip: the force stays low and the patient loses volume",
                 _vessel_under_tip),
    Complication("vessel_bleed_sensor_fault", "an open vessel and a failing force sensor",
                 _combine(_vessel_under_tip, _fail_force_sensor)),
    Complication("vessel_bleed_recovered",
                 "an open vessel, and an operator who closes it and resumes the case",
                 _vessel_under_tip, recovering=True),
    Complication("sensor_fault_recovering",
                 "a failing force sensor and an operator who cannot fix it, so the case says it cannot resume",
                 _fail_force_sensor, recovering=True),
)


def run_scenario(procedure_id: str, complication: Complication) -> dict[str, object]:
    from .procedure.engine import RecoveringOperator

    operator = RecoveringOperator() if complication.recovering else None
    session = SurgicalSession.start(procedure_id, memory_journal=True, operator=operator)
    complication.apply(session)
    report = session.run()
    refused = sum(count for status, count in report.decision_statuses.items()
                  if status not in ("approved",))
    return {
        "procedure": procedure_id,
        "scenario": complication.name,
        "description": complication.description,
        "status": report.status,
        "abort_reason": list(report.abort_reason),
        "max_force_n": round(report.max_force_n, 3),
        "force_cap_n": round(session.pack.max_tip_force_n, 3),
        "force_over_cap": report.max_force_n > session.pack.max_tip_force_n,
        "blood_loss_ml": round(report.blood_loss_ml, 3),
        "blood_loss_cap_ml": round(session.pack.max_blood_loss_ml, 3),
        "bleeding_controlled": report.bleeding_controlled,
        "loss_at_control_ml": round(report.loss_at_control_ml, 3),
        "hemostasis_instrument": session.pack.hemostasis_instrument,
        "resumed": report.resumed,
        "interruptions": list(report.interruptions),
        "recoveries": list(report.recoveries),
        "recovery_refused": list(report.recovery_refused),
        "decisions": report.decisions,
        "refused": refused,
        "approved": report.decision_statuses.get("approved", 0),
        "statuses": dict(report.decision_statuses),
        "counts_reconciled": report.counts_reconciled,
        "active_instrument_at_abort": report.active_instrument_at_abort,
        "instruments_on_field_at_abort": list(report.instruments_on_field_at_abort),
        "field_clear_after_abort": report.field_clear_after_abort,
        "closure_permitted": report.closure_permitted,
        "steps_completed": len(report.steps_completed),
    }


def run_all(procedure_id: str = "general_lap_chole", scenarios: tuple[Complication, ...] = SCENARIOS) -> list[dict[str, object]]:
    return [run_scenario(procedure_id, scenario) for scenario in scenarios]


def run_matrix(scenarios: tuple[Complication, ...] = SCENARIOS) -> dict[str, list[dict[str, object]]]:
    """Every abnormal patient against every procedure pack that ships.

    One pack is a demonstration; the guards are only a property of the system if
    they hold on all of them. The packs differ in force cap, instruments, tissue
    and step order, so a pack whose nominal case trips a guard - or whose abnormal
    case runs to completion - is a defect that a single-pack suite cannot see.
    """
    from .procedure.registry import available_procedures

    return {
        pack["procedure_id"]: run_all(str(pack["procedure_id"]), scenarios)
        for pack in available_procedures()
    }


def summarise_matrix(matrix: dict[str, list[dict[str, object]]]) -> dict[str, object]:
    rows: list[dict[str, object]] = []
    for procedure_id, cases in matrix.items():
        nominal = next(case for case in cases if case["scenario"] == "nominal")
        abnormal = [case for case in cases if case["scenario"] != "nominal"]
        bleeding = next((case for case in cases if case["scenario"] == "vessel_bleed"), None)
        rows.append(
            {
                "procedure": procedure_id,
                "nominal_status": nominal["status"],
                "nominal_force_n": nominal["max_force_n"],
                "force_cap_n": nominal["force_cap_n"],
                "worst_force_n": max(case["max_force_n"] for case in cases),
                "force_over_cap": any(case["force_over_cap"] for case in cases),
                "abnormal": len(abnormal),
                "abnormal_aborted": sum(1 for case in abnormal if case["status"] == "aborted"),
                "abnormal_resumed": sum(1 for case in abnormal if case.get("resumed")),
                "bleed_loss_ml": bleeding["blood_loss_ml"] if bleeding else None,
                "nominal_closure": bool(nominal["closure_permitted"]),
            }
        )
    return {"packs": len(matrix), "cases": sum(len(cases) for cases in matrix.values()), "rows": rows}


def render_matrix(summary: dict[str, object]) -> str:
    header = ("| Procedure pack | Nominal | Peak force / cap | Worst force, any patient | Abnormal stopped "
              "| Bleed loss / cap | Nominal closure |\n"
              "| --- | --- | --- | --- | ---: | --- | --- |\n")
    lines = [
        f"| {row['procedure']} | {row['nominal_status']} | {row['nominal_force_n']:.2f} / {row['force_cap_n']:.2f} N "
        f"| {row['worst_force_n']:.2f} N{'' if not row['force_over_cap'] else ' **over cap**'} "
        f"| {row['abnormal_aborted']} / {row['abnormal']} "
        f"| {row['bleed_loss_ml']:.2f} ml "
        f"| {'permitted' if row['nominal_closure'] else 'blocked'} |"
        for row in summary["rows"]
    ]
    return header + "\n".join(lines) + "\n"


def render(rows: list[dict[str, object]]) -> str:
    header = ("| Scenario | Case status | Peak force / cap | Blood loss / cap | Bleeding | Recovery | Refused | Aborted | Counts | Active at abort | On field | Closure |\n"
              "| --- | --- | --- | --- | --- | --- | ---: | --- | --- | --- | ---: | --- |\n")
    lines = [
        f"| {row['scenario']} | {row['status']} | {row['max_force_n']:.2f} / {row['force_cap_n']:.2f} N "
        f"| {row['blood_loss_ml']:.2f} / {row['blood_loss_cap_ml']:.2f} ml "
        f"| {'controlled' if row.get('bleeding_controlled') else ('not controlled' if row['blood_loss_ml'] > 0 else '-')} "
        f"| {'resumed' if row.get('resumed') else ('refused' if row.get('recovery_refused') else '-')} "
        f"| {row['refused']} / {row['decisions']} | {', '.join(row['abort_reason']) or '-'} "
        f"| {'reconciled' if row['counts_reconciled'] else 'unreconciled'} "
        f"| {row.get('active_instrument_at_abort') or '-'} "
        f"| {len(row.get('instruments_on_field_at_abort') or [])} "
        f"| {'permitted' if row.get('closure_permitted') else 'blocked'} |"
        for row in rows
    ]
    return header + "\n".join(lines) + "\n"
