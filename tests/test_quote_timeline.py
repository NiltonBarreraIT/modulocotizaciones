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
    def test_first_events_and_actor_attribution(self):
        events = [
            event("crear_solicitud", 25, 1),
            event("tomar_solicitud", 27),
            event("editar", 39, 1),
            event("editar_datos_comerciales", 40, 1),
            event("editar_comercial", 45),
            event("flujo", 47, workflow_status="en_revision"),
            event("entregar_oferta", 51, 3),
            event("editar_comercial", 52),
            event("flujo", 55, workflow_status="en_revision"),
        ]
        milestones, durations = build_quote_timeline(events, "entregada", "enviada")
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

    def test_imported_and_reassigned_quotes(self):
        milestones, durations = build_quote_timeline(
            [event("importar", 25, 1)], "entregada", "enviada"
        )
        self.assertEqual(milestones[0]["status"], "Sin registro")
        self.assertEqual(durations, [])

        milestones, durations = build_quote_timeline(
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
        milestones, _ = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(milestones[2]["status"], "Sin registro")
        self.assertIsNone(milestones[2]["at"])

        events.append(event("editar", 39, 1, area="Instrumentación"))
        milestones, _ = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(milestones[2]["at"], "2026-12-08T16:39:00+00:00")
        self.assertEqual(milestones[2]["actor"], "usuario1")

    def test_undated_or_out_of_order_events_produce_no_duration(self):
        events = [
            event("crear_solicitud", 25, 1),
            event("editar_comercial", 27),
            event("tomar_solicitud", 30) | {"at": None},
        ]
        milestones, durations = build_quote_timeline(
            events, "en_cotizacion", "borrador"
        )
        self.assertEqual(milestones[1]["status"], "Sin registro")
        self.assertEqual(durations, [])

        events[2] = event("tomar_solicitud", 30)
        _, durations = build_quote_timeline(events, "en_cotizacion", "borrador")
        self.assertEqual(len(durations), 1)
        self.assertEqual(durations[0]["elapsed"], "5 min")
