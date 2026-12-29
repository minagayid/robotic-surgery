"""Surgeon-console web dashboard for a simulated case.

A small standard-library HTTP server with a JSON API and one HTML page. It shows
the live phase, the instrument on the field, the force against its limit, the
supervisor's decision counts, the event stream, and a plan view of the work
envelope. It is a development console, not a certified user interface: a real
console needs IEC 62366 usability engineering, alarm management, and a validated
display chain.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .instruments import get_spec
from .procedure.engine import RESOLVABLE_BY, RecoveryAction, RecoveringOperator
from .procedure.registry import load_procedure
from .procedure.registry import available_procedures
from .session import SurgicalSession


@dataclass
class ConsoleState:
    session: SurgicalSession | None = None
    thread: threading.Thread | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_report: dict[str, Any] | None = None
    error: str | None = None
    # A stop that is waiting for the operator. Nothing resumes the case until a
    # confirmed action arrives; if nothing arrives within the timeout the case
    # stops, which is the safe default.
    last_procedure_id: str | None = None
    pending_recovery: dict[str, Any] | None = None
    recovery_timeout_s: float = 30.0
    last_refusal: str | None = None
    _decision: threading.Event = field(default_factory=threading.Event)
    _choice: str | None = None

    # ------------------------------------------------------------- recovery
    def offer_recovery(self, step_id: str, reasons: tuple[str, ...], patient_state: dict[str, Any]) -> RecoveryAction | None:
        """Put the stop in front of the operator and wait for a confirmed action.

        The refusal path is built first: when no action in this simulation can
        resolve what stopped the case, the page is told why, and the case stops.
        """
        resolvable = [reason for reason in reasons if reason in RESOLVABLE_BY]
        options: list[dict[str, Any]] = []
        blocked: str | None = None
        if not resolvable or len(resolvable) != len(reasons):
            unrepresentable = [reason for reason in reasons if reason not in RESOLVABLE_BY]
            blocked = "no action in this simulation resolves: " + ", ".join(unrepresentable)
        else:
            for action in sorted({RESOLVABLE_BY[reason] for reason in resolvable}):
                if action == "control_bleeding":
                    instrument = patient_state.get("hemostasis_instrument") or ""
                    vessels = list(patient_state.get("open_vessels") or [])
                    if not instrument:
                        blocked = "this pack carries no instrument that can close a vessel"
                        continue
                    options.append({
                        "action": action,
                        "target": ", ".join(vessels) or "the open vessel",
                        "description": f"close {', '.join(vessels) or 'the open vessel'} with {instrument}",
                    })
                elif action == "re_register_calibration":
                    options.append({
                        "action": action,
                        "target": str(patient_state.get("calibration_id") or "-"),
                        "description": "re-register the camera and re-attest the calibration id",
                    })
        self._decision.clear()
        self._choice = None
        self.last_refusal = None
        self.pending_recovery = {
            "step_id": step_id,
            "reasons": list(reasons),
            "options": options,
            "blocked": blocked,
            "blood_loss_ml": patient_state.get("blood_loss_ml"),
            "open_vessels": list(patient_state.get("open_vessels") or []),
        }
        if not options:
            # No action can resolve this. Leave the explanation on the page until
            # the next case starts: a disabled button with no reason is worse than
            # a sentence that says why the case cannot be rescued.
            self.last_refusal = blocked or "no_action_available"
            return None
        answered = self._decision.wait(self.recovery_timeout_s)
        choice = self._choice
        self.pending_recovery = None
        if not answered or not choice:
            self.last_refusal = f"no confirmed decision within {self.recovery_timeout_s:.0f}s"
            return None
        if choice == "none":
            self.last_refusal = "operator declined to resume"
            return None
        chosen = next((option for option in options if option["action"] == choice), None)
        if chosen is None:
            self.last_refusal = f"unknown action {choice}"
            return None
        return RecoveryAction(choice, chosen["description"], tuple(resolvable))

    def next_step_of(self, session: SurgicalSession) -> dict[str, Any]:
        """What the pack says comes next, and what it requires - not what to do.

        When it cannot be determined from the pack, this says so. A console that
        guesses the nearest step would be inventing a procedure.
        """
        return session.engine.upcoming()

    def interlocks_of(self, session: SurgicalSession) -> dict[str, Any]:
        """What each phase requires, and what would happen if it were checked now.

        Three states, not two: ok, failed, and missing - a required interlock that
        was never attested cannot be evaluated, and a panel that shows it green
        because it could not read it is worse than no panel.
        """
        board = session.supervisor.interlocks.snapshot()
        active = session.supervisor.phase.phase_id if session.supervisor.phase else None
        phases: list[dict[str, Any]] = []
        for phase in session.pack.phases:
            items: list[dict[str, Any]] = []
            for name in phase.required_interlocks:
                item = board.get(name)
                if item is None:
                    items.append({"name": name, "state": "missing",
                                  "detail": "never attested, so it cannot be evaluated"})
                else:
                    items.append({"name": name, "state": "ok" if item.get("ok") else "failed",
                                  "detail": str(item.get("detail") or "")})
            phases.append({
                "id": phase.phase_id,
                "title": phase.title,
                "required": items,
                "active": phase.phase_id == active,
                "would_fail": sum(1 for item in items if item["state"] == "failed"),
                "unknown": sum(1 for item in items if item["state"] == "missing"),
            })
        return {
            "phases": phases,
            "active": active,
            "attestable": list(session.engine.care_team.attestable),
        }

    def briefing(self, procedure_id: str) -> dict[str, Any]:
        """What the pack expects and what its instruments can do, before anything runs.

        This is the half an operator needs before pressing Run: the envelope the case
        will be held to, the instruments and their limits, and the caps that will stop
        it. It reads the pack and the instrument catalogue, so it cannot drift from
        what the case will actually enforce.
        """
        pack = load_procedure(procedure_id)
        instruments = []
        for instrument_id in pack.instruments:
            spec = get_spec(instrument_id)
            instruments.append({
                "instrument_id": instrument_id,
                "name": spec.name,
                "kind": spec.kind,
                "max_tip_force_n": spec.max_tip_force_n,
                "max_energy_w": spec.max_energy_w,
                "max_rpm": spec.max_rpm,
                "max_uses": spec.max_uses,
                "single_use": spec.single_use,
                "hemostasis": instrument_id == pack.hemostasis_instrument,
            })
        return {
            "procedure_id": pack.procedure_id,
            "name": pack.name,
            "specialty": pack.specialty,
            "species": pack.species,
            "autonomy_ceiling": pack.autonomy_ceiling,
            "limits": {
                "max_tip_force_n": pack.max_tip_force_n,
                "max_energy_w": pack.max_energy_w,
                "max_rpm": pack.max_rpm,
                "max_speed_mps": pack.max_speed_mps,
                "max_blood_loss_ml": pack.max_blood_loss_ml,
            },
            "hemostasis_instrument": pack.hemostasis_instrument,
            "phases": [{"id": phase.phase_id, "title": phase.title, "steps": len(phase.steps)}
                       for phase in pack.phases],
            "steps": sum(len(phase.steps) for phase in pack.phases),
            "tissue": [{"name": body["name"], "kind": body.get("kind", "tissue"),
                        "radius_mm": round(float(body.get("radius_m", 0.0)) * 1000, 1)}
                       for body in pack.tissue],
            "instruments": instruments,
        }

    def comparison(self, procedure_id: str, against: str | None = None) -> dict[str, Any]:
        """What changes between two packs, on the things that change a decision.

        Computed from the packs and the catalogue, never a written table: a literal
        comparison would be a second source of truth and would drift. It reports
        differences and nothing else - it does not rank the packs, because "this pack
        is safer" is a clinical claim this simulation cannot support.
        """
        current = self.briefing(procedure_id)
        if not against or against == procedure_id:
            return {"procedure": current["procedure_id"], "against": None, "changes": []}
        other = self.briefing(against)
        changes: list[dict[str, Any]] = []

        def note(field: str, before: Any, after: Any) -> None:
            if before != after:
                changes.append({"field": field, "before": before, "after": after})

        for key, label in (
            ("max_tip_force_n", "force cap (N)"),
            ("max_energy_w", "energy cap (W)"),
            ("max_rpm", "rpm cap"),
            ("max_speed_mps", "speed cap (m/s)"),
            ("max_blood_loss_ml", "loss cap (ml)"),
        ):
            note(label, other["limits"][key], current["limits"][key])
        note("steps", other["steps"], current["steps"])
        note("phases", len(other["phases"]), len(current["phases"]))
        note("autonomy ceiling", other["autonomy_ceiling"], current["autonomy_ceiling"])
        note("closes a vessel with",
             other["hemostasis_instrument"] or "nothing in this pack",
             current["hemostasis_instrument"] or "nothing in this pack")
        before = {item["instrument_id"]: item for item in other["instruments"]}
        after = {item["instrument_id"]: item for item in current["instruments"]}
        for added in sorted(set(after) - set(before)):
            item = after[added]
            changes.append({
                "field": "instrument added",
                "before": "-",
                "after": f"{added} ({item['max_tip_force_n']:.0f} N, "
                         f"{item['max_energy_w']:.0f} W, {item['max_rpm']:.0f} rpm)",
            })
        for removed in sorted(set(before) - set(after)):
            changes.append({"field": "instrument removed", "before": removed, "after": "-"})
        for shared in sorted(set(before) & set(after)):
            note(f"{shared} force limit (N)",
                 before[shared]["max_tip_force_n"], after[shared]["max_tip_force_n"])
            note(f"{shared} energy limit (W)",
                 before[shared]["max_energy_w"], after[shared]["max_energy_w"])
        return {"procedure": current["procedure_id"], "against": other["procedure_id"], "changes": changes}

    def decide_recovery(self, action: str) -> bool:
        """Record the operator's confirmed choice and let the case thread continue.

        Refused when nothing is waiting, and refused when what is waiting cannot be
        resumed at all: a confirm must never resume something the engine has said it
        cannot represent.
        """
        pending = self.pending_recovery
        if pending is None:
            return False
        if pending.get("blocked") or not pending.get("options"):
            return False
        self._choice = action
        self._decision.set()
        return True

    def refusal_reason(self) -> str:
        """Why a confirm was refused, in a sentence the caller can show."""
        pending = self.pending_recovery
        if pending is None:
            return "no stop is waiting for an operator"
        if pending.get("blocked"):
            return str(pending["blocked"])
        if self.last_refusal:
            return str(self.last_refusal)
        return "the stop has no action this simulation can perform"

    def start(self, procedure_id: str) -> bool:
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return False
            session = SurgicalSession.start(
                procedure_id,
                memory_journal=True,
                case_id=f"console-{procedure_id}",
                operator=ConsoleOperator(state=self),
            )
            self.session = session
            self.last_procedure_id = procedure_id
            self.last_report = None
            self.error = None
            self.pending_recovery = None
            self.last_refusal = None

            def run() -> None:
                try:
                    self.last_report = session.run().to_dict()
                except Exception as exc:  # pragma: no cover - defensive, surfaced to the page
                    self.error = f"{type(exc).__name__}: {exc}"

            self.thread = threading.Thread(target=run, daemon=True, name="surgical-case")
            self.thread.start()
            return True

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            session = self.session
            if session is None:
                return {"running": False, "procedures": available_procedures()}
            summary = dict(session.supervisor.summary())
            events = session.journal.records[-60:] if hasattr(session.journal, "records") else []
            return {
                "running": bool(self.thread and self.thread.is_alive()),
                "procedure": session.pack.procedure_id,
                "name": session.pack.name,
                "specialty": session.pack.specialty,
                "species": session.pack.species,
                "phases": [phase.phase_id for phase in session.pack.phases],
                "phase": summary.get("phase"),
                "force_n": round(session.patient.contact_force(), 3),
                "force_limit_n": session.pack.max_tip_force_n,
                # The bleeding state, live. An operator who cannot see the loss
                # climbing is looking at a dashboard, not a case.
                "bleeding": {
                    "loss_ml": round(session.patient.blood_loss_ml, 3),
                    "cap_ml": round(session.pack.max_blood_loss_ml, 3),
                    "rate_ml_per_s": round(session.patient.bleed_rate_ml_per_s(), 3),
                    "open_vessels": sorted(session.patient.open_vessels),
                    "closed_vessels": sorted(session.patient.closed_vessels),
                    "controlled": session.patient.bleeding_controlled,
                    "loss_at_control_ml": round(session.patient.loss_at_control_ml, 3),
                    "hemostasis_instrument": session.pack.hemostasis_instrument,
                },
                # What the case record says, not what the numbers say: every stop,
                # every operator action, every refusal. A resumed case must never
                # read as a clean one on this page.
                "record": {
                    "interruptions": list(session.engine.report.interruptions),
                    "recoveries": list(session.engine.report.recoveries),
                    "refused": list(session.engine.report.recovery_refused),
                    "resumed": bool(session.engine.report.resumed),
                },
                "pending_recovery": self.pending_recovery,
                "last_refusal": self.last_refusal,
                "interlocks": self.interlocks_of(session),
                "next_step": self.next_step_of(session),
                "tip": [round(value, 5) for value in session.patient.tip()],
                "joints": [round(value, 4) for value in session.patient.joints],
                "bodies": [body.to_dict() for body in session.patient.bodies],
                "fixtures": [
                    {"id": fixture.fixture_id, "center": list(fixture.center), "radius_m": fixture.radius_m}
                    for fixture in getattr(session.supervisor.fixtures, "fixtures", ())
                    if hasattr(fixture, "center") and hasattr(fixture, "radius_m")
                ],
                "path": [[round(v, 5) for v in record.tip] for record in session.patient.history[-400:]],
                "supervisor": summary,
                "instruments": session.instruments.snapshot(),
                "events": events,
                "report": self.last_report,
                "error": self.error,
                "procedures": available_procedures(),
            }

    def emergency_stop(self) -> None:
        with self.lock:
            if self.session is not None:
                self.session.patient.trigger_estop()


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Surgical console (simulated)</title>
<style>
:root{--bg:#0b0e14;--panel:#151a24;--line:#232b3a;--text:#dde5f0;--dim:#8b97a8;--ok:#3ddc97;--warn:#ffc857;--bad:#ff5c5c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 ui-monospace,Menlo,Consolas,monospace}
header{display:flex;gap:16px;align-items:center;padding:12px 18px;border-bottom:1px solid var(--line)}
h1{font-size:15px;margin:0;font-weight:600;letter-spacing:.02em}
main{display:grid;grid-template-columns:1.4fr 1fr;gap:14px;padding:14px 18px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px}
.panel h2{font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--dim);margin:0 0 8px}
canvas{width:100%;height:300px;display:block;background:#0f131b;border-radius:6px}
.row{display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px dashed #1e2532}
.row:last-child{border-bottom:0}
.value{color:var(--text)}.dim{color:var(--dim)}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px}
.ok{background:#123326;color:var(--ok)}.warn{background:#332a12;color:var(--warn)}.bad{background:#33161a;color:var(--bad)}
select,button{background:#0f131b;color:var(--text);border:1px solid var(--line);border-radius:6px;padding:6px 10px;font:inherit}
button{cursor:pointer}button:hover{border-color:#3a4a63}
pre{max-height:220px;overflow:auto;margin:0;font-size:12px;color:var(--dim)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
</style></head><body>
<header>
  <h1>Robotic surgery console &middot; simulated patient</h1>
  <select id="procedure"></select>
  <button id="run">Run case</button>
  <button id="estop" style="border-color:#5c2a2a;color:#ff9a9a">Emergency stop</button>
  <span id="status" class="badge ok">idle</span>
  <span id="record" class="badge ok">no stop</span>
</header>
<main>
  <section class="panel" id="recovery_panel" style="grid-column:1/3;display:none;border-color:#5c2a2a">
    <h2>Case stopped &middot; operator action required</h2><div id="recovery"></div>
  </section>
  <section class="panel" id="briefing_panel" style="grid-column:1/3">
    <h2>Case briefing &middot; what this pack expects</h2><div id="briefing"></div>
    <h2 style="margin-top:12px">Changes against the last run</h2><div id="compare"></div>
    <h2 style="margin-top:12px">Last run</h2><div id="last_run"></div>
  </section>
  <section class="panel">
    <h2>Plan view (depth vs lateral offset)</h2>
    <canvas id="scene" width="760" height="300"></canvas>
    <div class="grid2" style="margin-top:10px">
      <div><h2>Case</h2><div id="case"></div>
        <h2 style="margin-top:10px">Next step, from the pack</h2><div id="next"></div></div>
      <div><h2>Force</h2><div id="force"></div></div>
    </div>
  </section>
  <section class="panel">
    <h2>Interlocks &middot; required, attested, would fail now</h2><div id="interlocks"></div>
    <h2 style="margin-top:12px">Supervisor</h2><div id="supervisor"></div>
    <h2 style="margin-top:12px">Instruments</h2><div id="instruments"></div>
  </section>
  <section class="panel">
    <h2>Bleeding</h2><div id="bleeding"></div>
  </section>
  <section class="panel">
    <h2>Case record</h2><div id="record_detail"></div>
  </section>
  <section class="panel" style="grid-column:1/3">
    <h2>Event stream <button id="eventview" style="float:right;font-size:11px;padding:2px 9px">raw</button></h2><pre id="events"></pre>
  </section>
</main>
<script>
const state = {snapshot:null};
function el(id){return document.getElementById(id)}
function row(k,v){return `<div class="row"><span class="dim">${k}</span><span class="value">${v}</span></div>`}
async function loadProcedures(){
  const data = await (await fetch('/api/state')).json();
  const select = el('procedure');
  if(select.options.length === 0){
    for(const p of data.procedures){ const o=document.createElement('option'); o.value=p.procedure_id; o.textContent=`${p.procedure_id} (${p.specialty})`; select.appendChild(o);} }
  if(data.procedure){ select.value = data.procedure; }
}
function draw(s){
  const c = el('scene'), ctx = c.getContext('2d');
  ctx.clearRect(0,0,c.width,c.height);
  if(!s.bodies){return}
  const pts = s.bodies.map(b=>b.center).concat(s.path||[], [s.tip||[0,0,0]]);
  const xs = pts.map(p=>p[0]), ys = pts.map(p=>p[1]);
  const x0=Math.min(...xs)-0.01, x1=Math.max(...xs)+0.01, y0=Math.min(...ys)-0.01, y1=Math.max(...ys)+0.01;
  const scale = Math.min((c.width-40)/(x1-x0), (c.height-40)/(y1-y0));
  const ox = 20 + ((c.width-40) - (x1-x0)*scale)/2;
  const oy = 20 + ((c.height-40) - (y1-y0)*scale)/2;
  const sx = v => ox + (v-x0)*scale;
  const sy = v => c.height - oy - (v-y0)*scale;
  ctx.strokeStyle='#232b3a'; ctx.strokeRect(1,1,c.width-2,c.height-2);
  for(const b of s.bodies){
    ctx.beginPath(); ctx.fillStyle = b.kind==='nerve'?'#e6d25a':(b.kind==='bone'?'#ded8c8':'#b04a4a');
    const r = Math.max(3, b.radius_m*scale);
    ctx.arc(sx(b.center[0]), sy(b.center[1]), r, 0, Math.PI*2); ctx.fill();
  }
  for(const f of s.fixtures||[]){
    ctx.beginPath(); ctx.strokeStyle='#eb4646'; ctx.lineWidth=2;
    const r = Math.max(4, f.radius_m*scale);
    ctx.arc(sx(f.center[0]), sy(f.center[1]), r, 0, Math.PI*2); ctx.stroke();
  }
  ctx.beginPath(); ctx.strokeStyle='#50dceb'; ctx.lineWidth=2;
  (s.path||[]).forEach((p,i)=>{ const x=sx(p[0]), y=sy(p[1]); i?ctx.lineTo(x,y):ctx.moveTo(x,y); }); ctx.stroke();
  if(s.tip){ ctx.beginPath(); ctx.fillStyle='#ffffff'; ctx.arc(sx(s.tip[0]), sy(s.tip[1]), 5, 0, Math.PI*2); ctx.fill(); }
}
function render(s){
  const badge = el('status');
  badge.textContent = s.running ? 'running' : (s.report ? s.report.status : 'idle');
  badge.className = 'badge ' + (s.running ? 'warn' : (s.report && s.report.status==='completed' ? 'ok':'bad'));
  el('case').innerHTML = row('procedure', s.procedure||'-') + row('phase', s.phase||'-') +
    row('species', s.species||'-') + row('tip x/y/z mm', s.tip? s.tip.map(v=>(v*1000).toFixed(1)).join(' / ') : '-') +
    row('steps done', s.report ? s.report.steps_completed.length : (s.events||[]).filter(e=>e.type==='step_completed').length);
  const nx = s.next_step||{determinable:false, reason:'no case'};
  el('next').innerHTML = nx.determinable
    ? row('step', `${nx.step_id} \u00b7 ${nx.kind}`) +
      row('phase', `${nx.phase_id} \u00b7 ${nx.phase_title}`) +
      row('instrument', nx.instrument_id||'none') +
      row('autonomy \u00b7 force limit', `${nx.autonomy} \u00b7 ${(nx.force_limit_n||0).toFixed(1)} N`) +
      row('requires', (nx.required_interlocks||[]).join(', ')||'no interlocks')
    : `<div class="row" style="display:block"><span class="dim">step</span> not determinable from the pack</div>` +
      `<div class="dim" style="padding:3px 0">${nx.reason}</div>`;
  const f = s.force_n||0, lim = s.force_limit_n||1;
  el('force').innerHTML = row('measured', f.toFixed(2)+' N') + row('limit', lim.toFixed(1)+' N') +
    row('margin', ((1-f/lim)*100).toFixed(0)+'%') + `<div style="margin-top:6px;height:8px;background:#1d2431;border-radius:4px"><div style="height:8px;border-radius:4px;width:${Math.min(100,f/lim*100)}%;background:${f/lim>0.8?'#ff5c5c':'#3ddc97'}"></div></div>`;
  const il = s.interlocks||{phases:[]};
  const ilColour = {ok:'#3ddc97', failed:'#ff5c5c', missing:'#ffc857'};
  const ilRows = (il.phases||[]).map(p => {
    const items = (p.required||[]).map(item =>
      `<div class="dim" style="padding-left:10px;color:${ilColour[item.state]||'#8b97a8'}">` +
      `${item.state === 'ok' ? 'pass' : (item.state === 'failed' ? 'FAIL' : 'unknown')} &middot; ${item.name}` +
      (item.detail ? ` &middot; ${item.detail}` : '') + '</div>').join('');
    const head = `<div style="margin-top:6px;${p.active?'color:#dde5f0':'color:#8b97a8'}">` +
      `${p.active ? '\u25b6 ' : ''}${p.id}${p.required && p.required.length ? '' : ' \u00b7 no interlocks required'}</div>`;
    return head + items;
  }).join('');
  const attestable = (il.attestable&&il.attestable.length)
    ? `<div class="dim" style="margin-bottom:6px">the team can attest: ${il.attestable.join(', ')}</div>` : '';
  el('interlocks').innerHTML = attestable + (ilRows || '<span class="dim">no case running</span>');
  const sup = s.supervisor||{};
  el('supervisor').innerHTML = row('decisions', sup.decisions||0) + row('approved', (sup.statuses||{}).approved||0) +
    row('rejected', (sup.statuses||{}).rejected||0) + row('e-stop', sup.estop_latched?'latched':'clear') +
    row('autonomy ceiling', sup.autonomy_ceiling||'-');
  const rep = s.report;
  el('last_run').innerHTML = rep ? (
    row('status', (rep.status||'-') + ((rep.abort_reason&&rep.abort_reason.length)? ' \u00b7 '+rep.abort_reason.join(', '):'')) +
    row('lost', (rep.blood_loss_ml||0).toFixed(2)+' ml' + (rep.bleeding_controlled? ' \u00b7 controlled at '+(rep.loss_at_control_ml||0).toFixed(2)+' ml':'')) +
    row('stops / resumes', ((rep.interruptions||[]).length)+' / '+((rep.recoveries||[]).length)) +
    row('closure', rep.closure_permitted? 'permitted' : 'blocked') +
    row('decisions', (rep.decisions||0)+' ('+((rep.decision_statuses||{}).rejected||0)+' refused)')
  ) : '<span class="dim">nothing yet</span>';
  const pr = s.pending_recovery;
  const recPanel = el('recovery_panel');
  if (pr) {
    recPanel.style.display = 'block';
    const head = `<div>stopped at <b>${pr.step_id||'-'}</b>: ${(pr.reasons||[]).join(', ')}</div>` +
      `<div class="dim">${(pr.blood_loss_ml||0).toFixed(2)} ml lost, open: ${((pr.open_vessels||[]).join(', ')||'none')}</div>`;
    if (pr.blocked) {
      el('recovery').innerHTML = head + `<div style="color:#ff5c5c;margin-top:6px">cannot resume: ${pr.blocked}</div>`;
    } else {
      const buttons = (pr.options||[]).map(o => `<div style="margin-top:8px;display:flex;gap:10px;align-items:center">` +
        `<button onclick="confirmAction('${o.action}')">Confirm ${o.action}</button>` +
        `<span class="dim">${o.description} &middot; target: ${o.target}</span></div>`).join('');
      el('recovery').innerHTML = head + buttons +
        `<div style="margin-top:8px"><button onclick="confirmAction('none')" style="border-color:#5c2a2a;color:#ff9a9a">Do not resume</button></div>`;
    }
  } else { recPanel.style.display = 'none'; }
  const bl = s.bleeding||{loss_ml:0,cap_ml:0,open_vessels:[],controlled:false};
  const cap = bl.cap_ml||0, loss = bl.loss_ml||0;
  const frac = cap>0 ? Math.min(100, loss/cap*100) : 0;
  const bleedColour = bl.open_vessels&&bl.open_vessels.length ? '#ff5c5c' : (frac>80 ? '#ffc857' : '#3ddc97');
  el('bleeding').innerHTML = row('loss', loss.toFixed(2)+' ml') +
    row('cap', cap>0 ? cap.toFixed(2)+' ml' : 'none set') +
    row('rate', (bl.rate_ml_per_s||0).toFixed(2)+' ml/s') +
    row('open vessels', (bl.open_vessels&&bl.open_vessels.length)? bl.open_vessels.join(', ') : 'none') +
    row('controlled', bl.controlled ? ('yes at '+ (bl.loss_at_control_ml||0).toFixed(2)+' ml') : 'no') +
    row('instrument', bl.hemostasis_instrument || 'none that can close one') +
    `<div style="margin-top:6px;height:8px;background:#1d2431;border-radius:4px"><div style="height:8px;border-radius:4px;width:${frac}%;background:${bleedColour}"></div></div>`;
  const rec = s.record||{interruptions:[],recoveries:[],refused:[],resumed:false};
  const stops = (rec.interruptions||[]).length;
  const recBadge = el('record');
  if (stops && rec.resumed) { recBadge.textContent = 'resumed after ' + stops + ' stop' + (stops>1?'s':''); recBadge.className = 'badge warn'; }
  else if (stops) { recBadge.textContent = 'stopped: ' + (rec.interruptions[0].reasons||[]).join(', '); recBadge.className = 'badge bad'; }
  else { recBadge.textContent = 'no stop'; recBadge.className = 'badge ok'; }
  const block = (title, lines, colour) => '<div style="padding:5px 0;border-bottom:1px dashed #1e2532">' +
    `<div style="color:${colour}">${title}</div>` +
    lines.map(l => `<div class="dim">${l}</div>`).join('') + '</div>';
  const stopRows = (rec.interruptions||[]).map(i => block(
    'stopped at ' + (i.step_id||'-'),
    [(i.reasons||[]).join(', '),
     (i.blood_loss_ml||0).toFixed(2) + ' ml lost, open: ' + (((i.open_vessels||[]).length)? i.open_vessels.join(', ') : 'none'),
     'driving: ' + (i.active_instrument||'-') + ', on field: ' + ((i.on_field||[]).length)], '#ff5c5c')).join('');
  const actRows = (rec.recoveries||[]).map(a => block(
    'resumed by ' + (a.operator||'-'),
    [(a.action||'-') + ' - ' + (a.description||''),
     'at ' + (a.blood_loss_ml||0).toFixed(2) + ' ml, open: ' + (((a.open_vessels||[]).length)? a.open_vessels.join(', ') : 'none'),
     'credential: ' + (a.credential||'-')], '#ffc857')).join('');
  const refuseRows = (rec.refused||[]).map(r => block('refused', [r], '#8b97a8')).join('');
  el('record_detail').innerHTML = (stopRows || '<span class="dim">no stop on this case</span>') + actRows + refuseRows;
  const inst = s.instruments||{field:{}};
  el('instruments').innerHTML = Object.values(inst.field||{}).map(i=>row(i.instrument_id, `${i.uses}/${i.uses+i.remaining_uses} uses`)).join('') || '<span class="dim">none on field</span>';
  const events = s.events||[];
  if (eventView === 'raw') {
    el('events').textContent = events.slice(-40).map(fmtEvent).join(String.fromCharCode(10));
  } else {
    el('events').innerHTML = renderEventGroups(events);
  }
  draw(s);
}
function renderBriefing(b){
  if(!b) return;
  const lim = b.limits||{};
  const rows = row('procedure', (b.name||'-')+' ('+(b.specialty||'-')+', '+(b.species||'-')+')') +
    row('steps', (b.steps||0)+' in '+((b.phases||[]).length)+' phases') +
    row('force cap', (lim.max_tip_force_n||0).toFixed(1)+' N') +
    row('energy cap', (lim.max_energy_w||0).toFixed(0)+' W') +
    row('rpm cap', (lim.max_rpm||0).toFixed(0)) +
    row('speed cap', (lim.max_speed_mps||0).toFixed(3)+' m/s') +
    row('loss cap', (lim.max_blood_loss_ml||0).toFixed(1)+' ml') +
    row('autonomy ceiling', b.autonomy_ceiling||'-') +
    row('closes a vessel with', b.hemostasis_instrument || 'nothing in this pack');
  const inst = (b.instruments||[]).map(i => row(
    (i.name||i.instrument_id) + (i.hemostasis? ' (hemostasis)':''),
    (i.max_tip_force_n||0).toFixed(0)+' N \u00b7 ' +
    ((i.max_energy_w||0)? (i.max_energy_w+' W') : 'no energy') + ' \u00b7 ' +
    ((i.max_rpm||0)? (i.max_rpm+' rpm') : 'no rotation') + ' \u00b7 ' +
    (i.max_uses||1) + ((i.max_uses||1)>1? ' uses':' use'))).join('');
  el('briefing').innerHTML = rows + '<div style="margin-top:8px"></div>' + inst;
}
function renderCompare(c){
  if(!c) return;
  if(!c.against){
    el('compare').innerHTML = '<span class="dim">no previous run to compare against</span>';
    return;
  }
  if(!(c.changes||[]).length){
    el('compare').innerHTML = '<span class="dim">no difference against '+c.against+' on the caps, instruments or steps</span>';
    return;
  }
  el('compare').innerHTML = '<div class="dim" style="margin-bottom:4px">against '+c.against+'</div>' +
    c.changes.map(ch => row(ch.field, String(ch.before)+' \u2192 '+String(ch.after))).join('');
}
async function loadCompare(id){
  try{ const c = await (await fetch('/api/compare?procedure_id='+encodeURIComponent(id))).json(); renderCompare(c);}catch(e){}
}
async function loadBriefing(id){ try{ const b = await (await fetch('/api/pack?procedure_id='+encodeURIComponent(id))).json(); renderBriefing(b);}catch(e){} }
const EVENT_GROUPS = {
  stop: {label: 'stopped and refused', colour: '#ff5c5c', types: [
    'command_rejected', 'case_interrupted', 'recovery_refused', 'recovery_not_offered',
    'procedure_aborted', 'bleeding_uncontrolled', 'emergency_stop']},
  resume: {label: 'resumed and controlled', colour: '#ffc857', types: [
    'recovery_confirmed', 'case_resumed', 'bleeding_controlled']},
  instrument: {label: 'instruments', colour: '#dde5f0', types: [
    'instrument_loaded', 'instrument_ledger']},
  routine: {label: 'phases and steps', colour: '#8b97a8', types: [
    'procedure_started', 'procedure_completed', 'phase_started', 'phase_completed',
    'step_started', 'step_completed', 'check', 'checkpoint_confirmed', 'motion_completed',
    'fixture_clamp', 'procedure_note']},
};
const GROUP_ORDER = ['stop', 'resume', 'instrument', 'routine', 'other'];
function groupOf(type){
  for (const key of Object.keys(EVENT_GROUPS)) {
    if (EVENT_GROUPS[key].types.indexOf(type) >= 0) return key;
  }
  return 'other';   // never dropped: an unrecognised event is still shown
}
function fmtEvent(e){
  return `${String(e.time_ns||0).padStart(12)} ${e.type} ${e.step_id||e.phase_id||''}`;
}
function renderEventGroups(events){
  const buckets = {};
  GROUP_ORDER.forEach(key => { buckets[key] = []; });
  events.forEach(e => { buckets[groupOf(e.type)].push(e); });
  return GROUP_ORDER.map(key => {
    const items = buckets[key];
    if (!items.length) return '';
    const meta = EVENT_GROUPS[key] || {label: 'unrecognised event types (shown, not dropped)', colour: '#ffc857'};
    const head = `<div style="color:${meta.colour};margin-top:8px">${meta.label} \u00b7 ${items.length}</div>`;
    const rows = items.slice(-6).map(e => `<div style="color:${meta.colour};opacity:${key==='routine'?0.75:1}">` +
      `${fmtEvent(e)}</div>`).join('');
    return head + rows;
  }).join('') || '<span class="dim">no events yet</span>';
}
let eventView = 'grouped';
async function tick(){ try{ const s = await (await fetch('/api/state')).json(); state.snapshot=s; render(s);}catch(e){} }
el('run').onclick = async () => { await fetch('/api/run', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({procedure_id: el('procedure').value})}); tick(); };
el('estop').onclick = async () => { await fetch('/api/estop', {method:'POST'}); tick(); };
el('eventview').onclick = () => { eventView = (eventView === 'grouped') ? 'raw' : 'grouped'; el('eventview').textContent = (eventView === 'grouped') ? 'raw' : 'grouped'; tick(); };
window.confirmAction = async (action) => { await fetch('/api/recover', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({action})}); tick(); };
el('procedure').addEventListener('change', (e) => { loadBriefing(e.target.value); loadCompare(e.target.value); });
loadProcedures().then(() => {
  const wanted = new URLSearchParams(location.search).get('procedure');
  if (wanted && [...el('procedure').options].some(o => o.value === wanted)) el('procedure').value = wanted;
  loadBriefing(el('procedure').value); loadCompare(el('procedure').value); tick();
}); setInterval(tick, 700);
</script></body></html>
"""


@dataclass
class ConsoleOperator(RecoveringOperator):
    """The operator at the console: the case waits for a confirmed action."""

    state: ConsoleState | None = None
    operator_id: str = "console-operator-01"
    credential: str = "console-confirmed"

    def recover(self, step_id: str, reasons: tuple[str, ...], patient_state: dict[str, Any]):
        if self.state is None:  # pragma: no cover - defensive
            return None
        return self.state.offer_recovery(step_id, reasons, patient_state)


class ConsoleHandler(BaseHTTPRequestHandler):
    state: ConsoleState
    server_version = "SurgicalConsole/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet by default
        _ = (fmt, args)

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/state":
            self._send(200, json.dumps(self.state.snapshot()).encode("utf-8"))
            return
        if parsed.path == "/api/pack":
            query = parse_qs(parsed.query)
            procedure_id = (query.get("procedure_id") or ["general_lap_chole"])[0]
            try:
                body = json.dumps(self.state.briefing(procedure_id)).encode("utf-8")
            except KeyError:
                self._send(404, b'{"error":"unknown procedure"}')
                return
            self._send(200, body)
            return
        if parsed.path == "/api/compare":
            query = parse_qs(parsed.query)
            procedure_id = (query.get("procedure_id") or ["general_lap_chole"])[0]
            against = (query.get("against") or [self.state.last_procedure_id or ""])[0] or None
            try:
                body = json.dumps(self.state.comparison(procedure_id, against)).encode("utf-8")
            except KeyError:
                self._send(404, b'{"error":"unknown procedure"}')
                return
            self._send(200, body)
            return
        if parsed.path == "/api/events":
            query = parse_qs(parsed.query)
            since = int(query.get("since", ["0"])[0])
            session = self.state.session
            records = session.journal.records[since:] if session is not None and hasattr(session.journal, "records") else []
            self._send(200, json.dumps({"since": since, "events": records}).encode("utf-8"))
            return
        self._send(404, b'{"error":"not found"}')

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        parsed = urlparse(self.path)
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}") if length else {}
        if parsed.path == "/api/run":
            procedure_id = str(payload.get("procedure_id", "general_lap_chole"))
            started = self.state.start(procedure_id)
            self._send(200 if started else 409, json.dumps({"started": started, "procedure_id": procedure_id}).encode("utf-8"))
            return
        if parsed.path == "/api/recover":
            action = str(payload.get("action", ""))
            accepted = self.state.decide_recovery(action)
            body: dict[str, Any] = {"accepted": accepted, "action": action}
            if not accepted:
                # A refused confirm comes back with the sentence that says why, not
                # a bare error: the reason is the useful part.
                body["reason"] = self.state.refusal_reason()
            self._send(200 if accepted else 409, json.dumps(body).encode("utf-8"))
            return
        if parsed.path == "/api/estop":
            self.state.emergency_stop()
            self._send(200, b'{"stopped":true}')
            return
        self._send(404, b'{"error":"not found"}')


@dataclass
class ConsoleServer:
    state: ConsoleState = field(default_factory=ConsoleState)
    host: str = "127.0.0.1"
    port: int = 8765
    _server: ThreadingHTTPServer | None = None

    def serve_forever(self, procedure_id: str | None = None) -> None:
        handler = type("BoundConsoleHandler", (ConsoleHandler,), {"state": self.state})
        self._server = ThreadingHTTPServer((self.host, self.port), handler)
        if procedure_id:
            self.state.start(procedure_id)
        self._server.serve_forever()

    def shutdown(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
