"""Assemble and run one complete surgical case.

``SurgicalSession`` wires the pack, robot, instruments, supervisor, simulated
patient, and journal together. It is the object the CLI, the console, and the
verification suite all drive, so every path exercises the same code.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .events_bridge import FileJournal, JournalWriter, MemoryJournal
from .instruments import InstrumentManager
from .patient import SimulatedPatientSide, bodies_from_specs
from .procedure.engine import ProcedureEngine, ProcedureReport, SimulatedCareTeam, SimulatedOperator, fixtures_from_specs
from .procedure.model import ProcedurePack
from .procedure.registry import load_procedure
from .robot import RobotModel, robot_for_specialty
from .supervisor import ProcedureLimits, SurgicalSupervisor


@dataclass
class SurgicalSession:
    pack: ProcedurePack
    model: RobotModel
    instruments: InstrumentManager
    supervisor: SurgicalSupervisor
    patient: SimulatedPatientSide
    journal: JournalWriter
    engine: ProcedureEngine

    @classmethod
    def start(
        cls,
        procedure_id: str,
        *,
        journal_path: str | Path | None = None,
        case_id: str | None = None,
        speed_scale: float = 1.0,
        memory_journal: bool = False,
        operator: SimulatedOperator | None = None,
    ) -> "SurgicalSession":
        pack = load_procedure(procedure_id)
        model = robot_for_specialty(pack.specialty)
        instruments = InstrumentManager(pack.specialty)
        limits = ProcedureLimits(
            max_tip_force_n=pack.max_tip_force_n,
            max_energy_w=pack.max_energy_w,
            max_rpm=pack.max_rpm,
            max_speed_mps=pack.max_speed_mps,
            max_blood_loss_ml=pack.max_blood_loss_ml,
        )
        supervisor = SurgicalSupervisor(
            model=model,
            instruments=instruments,
            limits=limits,
            fixtures=fixtures_from_specs(pack.fixtures),
            autonomy_ceiling=pack.autonomy_ceiling,
        )
        bodies = bodies_from_specs(pack.tissue)
        patient = SimulatedPatientSide(model=model, bodies=bodies, joints=model.home, calibration_id="registered")
        if memory_journal:
            journal: JournalWriter = MemoryJournal()
        else:
            identifier = case_id or f"{procedure_id}-case"
            journal = FileJournal(journal_path or Path("runtime-data") / f"{identifier}.jsonl", identifier)
        engine = ProcedureEngine(
            pack=pack,
            model=model,
            instruments=instruments,
            supervisor=supervisor,
            patient=patient,
            journal=journal,
            operator=operator or SimulatedOperator(),
            care_team=SimulatedCareTeam(supervisor.interlocks),
            speed_scale=speed_scale,
        )
        return cls(pack, model, instruments, supervisor, patient, journal, engine)

    def run(self) -> ProcedureReport:
        return self.engine.run()

    def snapshot(self) -> dict[str, object]:
        return {
            "procedure": self.pack.procedure_id,
            "specialty": self.pack.specialty,
            "species": self.pack.species,
            "patient": self.patient.snapshot(),
            "supervisor": dict(self.supervisor.summary()),
            "instruments": dict(self.instruments.snapshot()),
        }
