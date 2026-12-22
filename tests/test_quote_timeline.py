import json
import unittest

from cotizaciones.quote_timeline import build_quote_timeline


def event(action, minute, user_id=2, **after):
    return {
        "action": action,
        "at": f"2026-12-08T16:{minute:02d}:00+00:00",
        "user_id": user_id,
        "username": f"usuario{user_id}",
        "before": "{}",
        "after": json.dumps(after),
    }


class QuoteTimelineTests(unittest.TestCase):
    def test_transfer_clears_current_take_until_recipient_accepts(self):
        events = [
            event("crear_solicitud", 20, 1),
            event("tomar_solicitud", 22, 2, estimator="usuario2"),
            event("derivar_solicitud", 25, 2, estimator="usuario3"),
        ]
        milestones, _, assignment = build_quote_timeline(
            events, "pendiente_asignacion", "borrador"
        )
        self.assertIsNone(milestones[1]["at"])
        self.assertIsNone(assignment)

        events.append(event("tomar_solicitud", 30, 3, estimator="usuario3"))
        milestones, _, assignment = build_quote_timeline(
            events, "en_cotizacion", "borrador"
        )
        self.assertEqual(milestones[1]["actor"], "usuario3")
        self.assertEqual(assignment["estimator"], "usuario3")

    def test_first_events_and_actor_attribution(self):
        events = [
            event("crear_solicitud", 25, 1),
            event("tomar_solicitud", 27, estimator="usuario2"),
            event("editar", 39, 1),
            event("editar_datos_comerciales", 40, 1),
            event("editar_comercial", 45),
            event("flujo", 47, workflow_status="en_revision"),
            event("entregar_oferta", 51, 3),
        ]
        milestones, durations, assignment = build_quote_timeline(
            events, "entregada", "enviada"
        )
        self.assertEqual(assignment["action"], "tomar_solicitud")
        self.assertEqual(
            [item["at"][14:16] for item in milestones],
            ["25", "27", "40", "45", "47", "51"],
        )
        self.assertEqual(milestones[2]["actor"], "usuario1")
        self.assertEqual(
            [item["elapsed"] for item in durations],
            ["2 min", "18 min", "20 min", "4 min"],
        )
        self.assertEqual(
            [item["actor"] for item in durations], [None, "usuario2", "usuario2", None]
        )

    def test_reopening_clears_old_review_and_shows_latest_detail_save(self):
        events = [
            event("tomar_solicitud", 27),
            event("editar_comercial", 40),
            event("flujo", 48, workflow_status="en_revision"),
            event("flujo", 51, workflow_status="aprobada"),
            event("flujo", 53, workflow_status="borrador"),
            event("editar_comercial", 53, 3),
        ]
        milestones, durations, _ = build_quote_timeline(
            events, "en_cotizacion", "borrador"
        )
        self.assertEqual(milestones[3]["at"], "2026-12-08T16:53:00+00:00")
        self.assertEqual(milestones[3]["actor"], "usuario3")
        self.assertIsNone(milestones[4]["at"])
        self.assertEqual(milestones[4]["status"], "Pendiente")
        self.assertEqual([item["elapsed"] for item in durations], ["13 min"])
        self.assertEqual(durations[0]["actor"], "usuario2")

        events.append(event("flujo", 55, 3, workflow_status="en_revision"))
        milestones, durations, _ = build_quote_timeline(
            events, "en_cotizacion", "en_revision"
        )
        self.assertEqual(milestones[4]["at"], "2026-12-08T16:55:00+00:00")
        self.assertEqual(milestones[4]["actor"], "usuario3")
        self.assertEqual([item["elapsed"] for item in durations], ["13 min", "28 min"])

    def test_correction_clears_old_delivery_until_new_delivery(self):
        events = [
            event("editar_comercial", 40),
            event("flujo", 45, workflow_status="en_revision"),
            event("flujo", 47, workflow_status="enviada"),
            event("solicitar_correccion", 50, 1),
            event("entregar_oferta", 55, 3),
        ]
        milestones, _, _ = build_quote_timeline(events, "en_correccion", "borrador")
        self.assertIsNone(milestones[5]["at"])
        milestones, _, _ = build_quote_timeline(events, "entregada", "borrador")
        self.assertIsNone(milestones[4]["at"])
        self.assertEqual(milestones[5]["at"], "2026-12-08T16:55:00+00:00")

    def test_imported_and_reassigned_quotes(self):
        milestones, durations, _ = build_quote_timeline(
            [event("importar", 25, 1)], "entregada", "enviada"
        )
        self.assertEqual(milestones[0]["status"], "Sin registro")
        self.assertEqual(durations, [])

        milestones, durations, _ = build_quote_timeline(
            [
                event("crear_solicitud", 25, 1),
                event("tomar_solicitud", 27),
                event("reasignar_solicitud", 30, 1),
                event("editar_comercial", 45),
            ],
            "en_cotizacion",
            "borrador",
        )
        self.assertEqual(milestones[4]["status"], "Pendiente")
        self.assertEqual(durations[1]["elapsed"], "18 min")
        self.assertIsNone(durations[1]["actor"])

    def test_historical_edit_requires_evidence_of_commercial_fields(self):
        events = [
            event("crear_solicitud", 25, 1),
            event("editar", 30, 1, descripcion="Ajuste"),
        ]
        milestones, _, _ = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(milestones[2]["status"], "Sin registro")
        self.assertIsNone(milestones[2]["at"])

        events.append(event("editar", 39, 1, area="Instrumentación"))
        milestones, _, _ = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(milestones[2]["at"], "2026-12-08T16:39:00+00:00")
        self.assertEqual(milestones[2]["actor"], "usuario1")

    def test_undated_or_out_of_order_events_produce_no_duration(self):
        events = [
            event("crear_solicitud", 25, 1),
            event("editar_comercial", 27),
            event("tomar_solicitud", 30) | {"at": None},
        ]
        milestones, durations, _ = build_quote_timeline(
            events, "en_cotizacion", "borrador"
        )
        self.assertEqual(milestones[1]["status"], "Sin registro")
        self.assertEqual(durations, [])

        events[2] = event("tomar_solicitud", 30)
        _, durations, _ = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(len(durations), 1)
        self.assertEqual(durations[0]["elapsed"], "5 min")

    def test_manual_assignment_completes_taken_milestone(self):
        milestones, durations, assignment = build_quote_timeline(
            [
                event("enviar_solicitud", 25, 2),
                event("reasignar_solicitud", 30, 1, estimator="usuario2"),
                event("reasignar_solicitud", 35, 1, estimator="usuario3"),
            ],
            "en_cotizacion",
            "borrador",
        )
        self.assertEqual(milestones[1]["at"], "2026-12-08T16:30:00+00:00")
        self.assertEqual(milestones[1]["actor"], "usuario1")
        self.assertEqual(assignment["estimator"], "usuario3")
        self.assertEqual(durations[0]["elapsed"], "5 min")

    def test_assignment_keeps_first_take_ignores_no_op_and_handles_release(self):
        events = [
            event("tomar_solicitud", 25, estimator="usuario2"),
            event("reasignar_solicitud", 26, 1, estimator="usuario2")
            | {"before": json.dumps({"estimator": "usuario2"})},
            event("editar_comercial", 30),
            event("flujo", 31, workflow_status="en_revision"),
            event("reasignar_solicitud", 35, 1, estimator="usuario3")
            | {"before": json.dumps({"estimator": "usuario2"})},
        ]
        milestones, durations, assignment = build_quote_timeline(
            events, "en_cotizacion", "en_revision"
        )
        self.assertEqual(milestones[1]["at"][14:16], "25")
        self.assertEqual(milestones[4]["at"][14:16], "31")
        self.assertEqual(assignment["estimator"], "usuario3")
        self.assertEqual(assignment["actor"], "usuario1")
        self.assertEqual(
            [item["actor"] for item in durations], ["usuario2", "usuario2"]
        )

        events.append(
            event("reasignar_solicitud", 38, 1, estimator="")
            | {"before": json.dumps({"estimator": "usuario3"})}
        )
        _, _, assignment = build_quote_timeline(
            events, "pendiente_asignacion", "borrador"
        )
        self.assertEqual(assignment["estimator"], "")

        events.append(event("tomar_solicitud", 40, 3, estimator="usuario3"))
        milestones, _, assignment = build_quote_timeline(
            events, "en_cotizacion", "borrador"
        )
        self.assertEqual(milestones[1]["actor"], "usuario2")
        self.assertEqual(assignment["actor"], "usuario3")

    def test_general_milestone_uses_latest_effective_change(self):
        events = [
            event("editar_datos_comerciales", 26),
            event("editar_comercial", 30),
            event("flujo", 31, workflow_status="en_revision"),
            event("editar_datos_comerciales", 35, 3),
            event("guardar_datos_comerciales", 36, 1),
        ]
        milestones, _, _ = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(milestones[2]["at"][14:16], "35")
        self.assertEqual(milestones[2]["actor"], "usuario3")
        self.assertEqual(milestones[3]["at"][14:16], "30")
        self.assertEqual(milestones[4]["status"], "Pendiente")
