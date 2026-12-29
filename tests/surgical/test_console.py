"""Console HTTP API."""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.request

from robotic_surgery.surgical.console import ConsoleServer


class ConsoleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ConsoleServer(port=8871)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        for _ in range(40):
            try:
                urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=0.5)
                break
            except Exception:
                time.sleep(0.05)

    def tearDown(self) -> None:
        self.server.shutdown()

    def test_page_and_state(self) -> None:
        page = urllib.request.urlopen("http://127.0.0.1:8871/", timeout=2).read().decode("utf-8")
        self.assertIn("Robotic surgery console", page)
        self.assertIn("/api/state", page)
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=2).read())
        self.assertIn("procedures", state)
        self.assertEqual(len(state["procedures"]), 8)

    def test_run_and_estop(self) -> None:
        request = urllib.request.Request(
            "http://127.0.0.1:8871/api/run",
            data=json.dumps({"procedure_id": "dental_implant"}).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        started = json.loads(urllib.request.urlopen(request, timeout=5).read())
        self.assertTrue(started["started"])
        time.sleep(1.0)
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=2).read())
        self.assertEqual(state["procedure"], "dental_implant")
        self.assertTrue(state["path"])
        estop = urllib.request.Request("http://127.0.0.1:8871/api/estop", data=b"", method="POST")
        self.assertEqual(urllib.request.urlopen(estop, timeout=2).status, 200)

    def test_the_event_stream_is_grouped_and_keeps_the_raw_view(self) -> None:
        page = urllib.request.urlopen("http://127.0.0.1:8871/", timeout=2).read().decode("utf-8")
        # the groups are computed in the page from the events, and an event type
        # that matches none of them is shown rather than dropped
        for marker in ("stopped and refused", "resumed and controlled", "instruments",
                       "phases and steps", "unrecognised event types"):
            self.assertIn(marker, page)
        self.assertIn('id="eventview"', page)
        self.assertIn("return 'other';", page)

    def test_the_page_shows_bleeding_and_the_case_record(self) -> None:
        page = urllib.request.urlopen("http://127.0.0.1:8871/", timeout=2).read().decode("utf-8")
        self.assertIn("Bleeding", page)
        self.assertIn("Case record", page)
        self.assertIn("resumed after", page)

    def test_a_resumed_case_is_never_shown_as_a_clean_one(self) -> None:
        """The console is the only place an operator would see this, so it has to say it."""
        from robotic_surgery.surgical.complications import SCENARIOS
        from robotic_surgery.surgical.procedure.engine import RecoveringOperator
        from robotic_surgery.surgical.session import SurgicalSession

        complication = next(item for item in SCENARIOS if item.name == "vessel_bleed_recovered")
        session = SurgicalSession.start("general_lap_chole", memory_journal=True, operator=RecoveringOperator())
        complication.apply(session)
        session.run()
        with self.server.state.lock:
            self.server.state.session = session
        state = self.server.state.snapshot()
        self.assertAlmostEqual(state["bleeding"]["loss_ml"], 50.0, places=2)
        self.assertAlmostEqual(state["bleeding"]["cap_ml"], 50.0, places=2)
        self.assertTrue(state["bleeding"]["controlled"])
        self.assertEqual(state["bleeding"]["open_vessels"], [])
        record = state["record"]
        self.assertTrue(record["resumed"])
        self.assertEqual(len(record["interruptions"]), 1)
        self.assertIn("projected_blood_loss_above_limit", record["interruptions"][0]["reasons"])
        self.assertEqual(record["recoveries"][0]["action"], "control_bleeding")

    def test_a_refused_resume_is_on_the_page_with_its_reason(self) -> None:
        from robotic_surgery.surgical.complications import SCENARIOS
        from robotic_surgery.surgical.procedure.engine import RecoveringOperator
        from robotic_surgery.surgical.session import SurgicalSession

        complication = next(item for item in SCENARIOS if item.name == "sensor_fault_recovering")
        session = SurgicalSession.start("general_lap_chole", memory_journal=True, operator=RecoveringOperator())
        complication.apply(session)
        session.run()
        with self.server.state.lock:
            self.server.state.session = session
        state = self.server.state.snapshot()
        self.assertFalse(state["record"]["resumed"])
        self.assertTrue(any("sensor_unhealthy" in reason for reason in state["record"]["refused"]))

    def test_the_recover_route_accepts_only_when_a_stop_is_pending(self) -> None:
        def post(payload: dict) -> int:
            request = urllib.request.Request(
                "http://127.0.0.1:8871/api/recover",
                data=json.dumps(payload).encode("utf-8"),
                headers={"content-type": "application/json"},
                method="POST",
            )
            return urllib.request.urlopen(request, timeout=3).status

        # nothing waiting: the route must not pretend an operator decided anything
        with self.assertRaises(urllib.error.HTTPError) as refused:
            post({"action": "control_bleeding"})
        self.assertEqual(refused.exception.code, 409)

        with self.server.state.lock:
            self.server.state.pending_recovery = {
                "step_id": "clip_artery", "reasons": ["projected_blood_loss_above_limit"],
                "options": [{"action": "control_bleeding", "target": "v", "description": "close v"}],
                "blocked": None,
            }
        self.assertEqual(post({"action": "control_bleeding"}), 200)
        self.assertEqual(self.server.state._choice, "control_bleeding")
        self.assertTrue(self.server.state._decision.is_set())
        with self.server.state.lock:
            self.server.state.pending_recovery = None

    # --------------------------------------------------- the operator's round trip
    def _post(self, payload: dict) -> tuple[int, dict]:
        request = urllib.request.Request(
            "http://127.0.0.1:8871/api/recover",
            data=json.dumps(payload).encode("utf-8"),
            headers={"content-type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _state(self) -> dict:
        with urllib.request.urlopen("http://127.0.0.1:8871/api/state", timeout=5) as response:
            return json.loads(response.read())

    def _start_stopped_case(self, scenario: str, timeout_s: float = 10.0):
        from robotic_surgery.surgical.complications import SCENARIOS
        from robotic_surgery.surgical.console import ConsoleOperator
        from robotic_surgery.surgical.session import SurgicalSession

        state = self.server.state
        state.recovery_timeout_s = timeout_s
        complication = next(item for item in SCENARIOS if item.name == scenario)
        session = SurgicalSession.start("general_lap_chole", memory_journal=True,
                                         operator=ConsoleOperator(state=state))
        complication.apply(session)
        with state.lock:
            state.session = session
        case = threading.Thread(target=session.run, daemon=True)
        case.start()
        for _ in range(100):
            pending = self._state().get("pending_recovery")
            if pending:
                return case, pending
            time.sleep(0.1)
        self.fail("the case never asked the operator for anything")

    def test_a_stopped_case_resumes_over_http_when_the_operator_confirms(self) -> None:
        case, pending = self._start_stopped_case("vessel_bleed_recovered")
        self.assertEqual([option["action"] for option in pending["options"]], ["control_bleeding"])
        self.assertEqual(pending["open_vessels"], ["cystic_artery_open"])
        status, body = self._post({"action": "control_bleeding"})
        self.assertEqual(status, 200)
        self.assertTrue(body["accepted"])
        case.join(30)
        self.assertFalse(case.is_alive())
        snapshot = self._state()
        self.assertTrue(snapshot["record"]["resumed"])
        self.assertEqual(len(snapshot["record"]["interruptions"]), 1)
        self.assertEqual(snapshot["record"]["recoveries"][0]["action"], "control_bleeding")
        self.assertTrue(snapshot["bleeding"]["controlled"])
        self.assertEqual(snapshot["bleeding"]["open_vessels"], [])

    def test_a_case_that_cannot_be_resumed_refuses_the_confirm_with_the_reason(self) -> None:
        case, pending = self._start_stopped_case("sensor_fault_recovering")
        self.assertTrue(pending["blocked"])
        status, body = self._post({"action": "control_bleeding"})
        self.assertEqual(status, 409)
        self.assertFalse(body["accepted"])
        self.assertIn("sensor_unhealthy", body["reason"])
        case.join(10)
        snapshot = self._state()
        self.assertFalse(snapshot["record"]["resumed"])
        self.assertTrue(any("sensor_unhealthy" in reason for reason in snapshot["record"]["refused"]))

    def test_no_confirmation_means_the_case_stops_and_the_refusal_says_so(self) -> None:
        case, pending = self._start_stopped_case("vessel_bleed_recovered", timeout_s=0.4)
        self.assertTrue(pending["options"])
        case.join(20)
        self.assertFalse(case.is_alive())
        snapshot = self._state()
        self.assertFalse(snapshot["record"]["resumed"])
        self.assertTrue(any("no confirmed decision" in reason for reason in snapshot["record"]["refused"]))
        status, body = self._post({"action": "control_bleeding"})
        self.assertEqual(status, 409)
        self.assertIn("no stop is waiting for an operator", body["reason"])

    def test_a_confirm_with_no_stop_is_refused_rather_than_resuming_something(self) -> None:
        status, body = self._post({"action": "control_bleeding"})
        self.assertEqual(status, 409)
        self.assertFalse(body["accepted"])
        self.assertIn("no stop is waiting", body["reason"])

    def test_a_new_case_does_not_inherit_the_last_refusal(self) -> None:
        state = self.server.state
        with state.lock:
            state.pending_recovery = {"step_id": "x", "reasons": ["sensor_unhealthy"],
                                      "options": [], "blocked": "cannot resume"}
            state.last_refusal = "cannot resume"
        self.assertTrue(state.start("dental_implant"))
        self.assertIsNone(state.pending_recovery)
        self.assertIsNone(state.last_refusal)
        for _ in range(100):
            with state.lock:
                if state.last_report is not None:
                    break
            time.sleep(0.1)

    def test_the_briefing_says_what_the_pack_expects(self) -> None:
        with urllib.request.urlopen(
                "http://127.0.0.1:8871/api/pack?procedure_id=general_lap_chole", timeout=3) as response:
            briefing = json.loads(response.read())
        self.assertEqual(briefing["procedure_id"], "general_lap_chole")
        self.assertEqual(briefing["steps"], 43)
        self.assertAlmostEqual(briefing["limits"]["max_tip_force_n"], 12.0)
        self.assertAlmostEqual(briefing["limits"]["max_blood_loss_ml"], 50.0)
        self.assertEqual(briefing["hemostasis_instrument"], "hook_mono_5")
        hemostasis = [i for i in briefing["instruments"] if i["hemostasis"]]
        self.assertEqual([i["instrument_id"] for i in hemostasis], ["hook_mono_5"])
        self.assertTrue(all(i["max_tip_force_n"] > 0 for i in briefing["instruments"]))

    def test_the_briefing_refuses_an_unknown_procedure(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen("http://127.0.0.1:8871/api/pack?procedure_id=nope", timeout=3)
        self.assertEqual(missing.exception.code, 404)

    def test_the_comparison_reports_what_changes_between_two_packs(self) -> None:
        with urllib.request.urlopen(
                "http://127.0.0.1:8871/api/compare?procedure_id=dental_implant&against=general_lap_chole",
                timeout=3) as response:
            comparison = json.loads(response.read())
        self.assertEqual(comparison["against"], "general_lap_chole")
        fields = {change["field"]: change for change in comparison["changes"]}
        self.assertEqual(fields["force cap (N)"]["before"], 12.0)
        self.assertEqual(fields["force cap (N)"]["after"], 20.0)
        self.assertEqual(fields["closes a vessel with"]["after"], "nothing in this pack")
        self.assertIn("instrument added", fields)
        # it reports differences only: no ranking, no verdict field anywhere
        self.assertEqual(set(comparison), {"procedure", "against", "changes"})
        for change in comparison["changes"]:
            self.assertEqual(set(change), {"field", "before", "after"})

    def test_a_pack_compared_with_itself_has_no_changes(self) -> None:
        with urllib.request.urlopen(
                "http://127.0.0.1:8871/api/compare?procedure_id=vet_ovh&against=vet_ovh",
                timeout=3) as response:
            comparison = json.loads(response.read())
        self.assertEqual(comparison["changes"], [])
        self.assertIsNone(comparison["against"])

    def test_the_interlocks_say_required_attested_and_would_fail_now(self) -> None:
        from robotic_surgery.surgical.session import SurgicalSession

        session = SurgicalSession.start("general_lap_chole", memory_journal=True)
        with self.server.state.lock:
            self.server.state.session = session
        snapshot = self.server.state.snapshot()
        interlocks = snapshot["interlocks"]
        self.assertEqual([phase["id"] for phase in interlocks["phases"]],
                         [phase.phase_id for phase in session.pack.phases])
        # nothing has been attested yet, so every required interlock is unknown -
        # never a pass. A panel that shows green because it could not read is worse
        # than no panel.
        states = {item["state"] for phase in interlocks["phases"] for item in phase["required"]}
        self.assertEqual(states, {"missing"})
        for phase in interlocks["phases"]:
            self.assertEqual(phase["would_fail"], 0)
            self.assertEqual(phase["unknown"], len(phase["required"]))
            for item in phase["required"]:
                self.assertEqual(set(item), {"name", "state", "detail"})
                self.assertIn("cannot be evaluated", item["detail"])

    def test_the_interlocks_report_passes_once_the_case_has_attested_them(self) -> None:
        from robotic_surgery.surgical.complications import SCENARIOS
        from robotic_surgery.surgical.procedure.engine import RecoveringOperator
        from robotic_surgery.surgical.session import SurgicalSession

        complication = next(item for item in SCENARIOS if item.name == "vessel_bleed_recovered")
        session = SurgicalSession.start("general_lap_chole", memory_journal=True, operator=RecoveringOperator())
        complication.apply(session)
        session.run()
        with self.server.state.lock:
            self.server.state.session = session
        interlocks = self.server.state.snapshot()["interlocks"]
        self.assertEqual(interlocks["active"], session.pack.phases[-1].phase_id)
        states = {item["state"] for phase in interlocks["phases"] for item in phase["required"]}
        self.assertEqual(states, {"ok"})
        # the phase the case ended in is marked, and the record has no verdict field
        self.assertTrue([phase for phase in interlocks["phases"] if phase["active"]])
        self.assertEqual(set(interlocks), {"phases", "active", "attestable"})

    def test_the_next_step_is_stated_not_recommended(self) -> None:
        from robotic_surgery.surgical.complications import SCENARIOS
        from robotic_surgery.surgical.session import SurgicalSession

        session = SurgicalSession.start("general_lap_chole", memory_journal=True)
        complication = next(item for item in SCENARIOS if item.name == "force_sensor_fault")
        complication.apply(session)
        session.run()
        with self.server.state.lock:
            self.server.state.session = session
        next_step = self.server.state.snapshot()["next_step"]
        self.assertTrue(next_step["determinable"])
        self.assertEqual(next_step["step_id"], "survey_abdomen")
        self.assertEqual(next_step["phase_id"], "access")
        self.assertEqual(next_step["required_interlocks"], ["anesthesia_ack", "sterile_field"])
        # requirements only: nothing that reads as advice
        self.assertEqual(set(next_step), {"determinable", "phase_id", "phase_title", "step_id",
                                          "kind", "instrument_id", "autonomy", "force_limit_n",
                                          "required_interlocks"})

    def test_the_next_step_says_when_it_cannot_be_determined(self) -> None:
        from robotic_surgery.surgical.session import SurgicalSession

        session = SurgicalSession.start("general_lap_chole", memory_journal=True)
        with self.server.state.lock:
            self.server.state.session = session
        next_step = self.server.state.snapshot()["next_step"]
        self.assertFalse(next_step["determinable"])
        self.assertIn("has not started", next_step["reason"])
        session.run()
        next_step = self.server.state.snapshot()["next_step"]
        self.assertFalse(next_step["determinable"])
        self.assertIn("defines no step after", next_step["reason"])

    def test_unknown_route(self) -> None:
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen("http://127.0.0.1:8871/nope", timeout=2)


if __name__ == "__main__":
    unittest.main()
