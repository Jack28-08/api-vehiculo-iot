from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.errors import ApplicationError
from app.models.continuous import ControlVector, OutputAck
from app.platform43 import voice_provider
from app.platform43.voice import Proposals
from app.platform43.voice_intent import ProviderIntent, analyze
from app.services.continuous import ContinuousControl, ControlIdentity, DeviceSettings
from app.services.coordination import VehicleCoordinator


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.time = 0.
        clock = lambda: self.time
        self.broker = ContinuousControl(VehicleCoordinator(clock), DeviceSettings(enabled=True, modalities=True), clock)
        self.buyer = ControlIdentity(1, 4, 1)
        self.guest = ControlIdentity(2, 4, 1, 3)
        self.link = self.broker.connect()
        self.challenge = 0
        self.snap()
        self.broker.monitor_link(self.buyer, True)
        self.broker.monitor_link(self.guest, True)

    def snap(self, wait=0):
        self.time += wait
        self.challenge += 1
        return self.broker.heartbeat(self.link, self.challenge)

    def direction(self, grant):
        gesture = uuid4()
        payload = ControlVector(barrera=grant["barrera"], gesto=gesture, secuencia=1, longitudinal=1, lateral=0)
        self.broker.acquire(1, payload)
        self.assertEqual(self.snap().longitudinal, 0)
        self.broker.update(1, payload.model_copy(update={"secuencia": 2}))
        return payload

    def test_switch_waits_in_neutral_and_fences_the_previous_token_and_vector(self):
        old = self.broker.arm_source(self.buyer, "vision")
        stale = self.direction(old)
        self.assertEqual(self.snap().longitudinal, 1)
        motion = self.broker.arm_source(self.buyer, "motion")
        self.assertEqual(motion["espera_ms"], 1000)
        with self.assertRaises(ApplicationError):
            self.broker.require_source(self.buyer, str(old["permiso"]), ("vision",))
        with self.assertRaises(ApplicationError):
            self.broker.update(1, stale.model_copy(update={"secuencia": 3}))
        for _ in range(2):
            self.assertEqual(self.snap(.5).longitudinal, 0)
        self.assertEqual(self.broker.require_source(self.buyer, str(motion["permiso"]), ("motion",))[0], "motion")

    def test_showcase_has_one_reservation_and_excludes_owner(self):
        with self.assertRaises(ApplicationError):
            self.broker.arm_source(self.guest, "manual")
        self.broker.set_exhibition(4, 1, 4)
        self.broker.bind_reservation(4, 1, 3, 2.5)
        self.assertEqual(self.broker.exhibition_time(4, 1), 0)
        self.assertEqual(self.broker.exhibition_time(4, 2, 3), 0)
        with self.assertRaises(ApplicationError):
            self.broker.arm_source(self.buyer, "manual")
        guest = self.broker.arm_source(self.guest, "manual")
        for _ in range(5):
            self.broker.require_source(self.guest, str(guest["permiso"]), ("manual",), renew=True)
            self.snap(.45)
        stale = self.direction(guest)
        self.assertLessEqual(self.snap().vigencia_ms, 250)
        self.assertEqual(self.snap(.3).longitudinal, 0)
        with self.assertRaises(ApplicationError):
            self.broker.update(1, stale.model_copy(update={"secuencia": 3}))
        self.assertEqual(self.broker.exhibition_time(4, 1, 3), 0)

    def test_monitor_disconnect_and_reconnect_require_explicit_arm(self):
        grant = self.broker.arm_source(self.buyer, "manual")
        self.direction(grant)
        self.broker.monitor_link(self.buyer, False)
        self.assertEqual(self.snap().longitudinal, 0)
        with self.assertRaises(ApplicationError):
            self.broker.arm_source(self.buyer, "manual")
        self.broker.monitor_link(self.buyer, True)
        with self.assertRaises(ApplicationError):
            self.broker.require_source(self.buyer, str(grant["permiso"]), ("manual",))

    def test_stop_revokes_mode_and_private_reconnect_starts_in_neutral(self):
        grant = self.broker.arm_source(self.buyer, "voice")
        self.assertTrue(self.broker.dispatch_pulse(1, str(grant["barrera"]), 2, 500))
        self.assertEqual(self.snap().codigo, 2)
        self.broker.stop(1)
        self.assertEqual(self.snap().codigo, 0)
        self.assertFalse(self.broker.dispatch_pulse(1, str(grant["barrera"]), 2, 500))
        old_device = self.link
        self.link = self.broker.connect()
        self.assertEqual(self.snap().vigencia_ms, 0)
        with self.assertRaises(ValueError):
            self.broker.heartbeat(old_device, self.challenge + 1)

    def test_expired_source_cannot_be_renewed_even_if_device_is_online(self):
        source = self.broker.arm_source(self.buyer, "manual")
        for _ in range(4):
            self.snap(.45)
        with self.assertRaises(ApplicationError):
            self.broker.require_source(self.buyer, str(source["permiso"]), ("manual",), renew=True)

    def test_simulation_only_requires_a_correlated_neutral_ack(self):
        broker = ContinuousControl(VehicleCoordinator(), DeviceSettings(
            enabled=True, modalities=True, simulation_only=True))
        device = broker.connect()
        first = broker.heartbeat(device, 1)
        self.assertFalse(broker.capability(1).disponible)
        wrong = OutputAck(secuencia=first.secuencia, estado="liberado", mascara=0, simulado=False)
        broker.heartbeat(device, 2)
        with self.assertRaises(ValueError):
            broker.report(device, wrong)
        device = broker.connect()
        first = broker.heartbeat(device, 1)
        ack = OutputAck(secuencia=first.secuencia, estado="liberado", mascara=0, simulado=True)
        broker.heartbeat(device, 2)
        self.assertTrue(broker.report(device, ack)["simulado"])
        self.assertTrue(broker.capability(1).disponible)


class VoiceTests(unittest.TestCase):
    def test_gemini_receives_audio_only_mp4_as_m4a(self):
        payload = '{"transcripcion":"avanza","intencion":"avanzar","solicitada_ms":null}'
        reply = {"candidates": [{"content": {"parts": [{"text": payload}]}}]}
        with patch.object(voice_provider, "_json", return_value=reply) as vendor:
            transcript, intent = voice_provider._gemini(b"isolated audio", "audio/mp4", "fixture")
        self.assertEqual(transcript, "avanza")
        self.assertEqual(intent.intencion, "avanzar")
        inline = vendor.call_args.args[1]["contents"][0]["parts"][1]["inlineData"]
        self.assertEqual(inline["mimeType"], "audio/m4a")

    def test_spanish_commands_and_bounded_duration(self):
        cases = [
            ("Por favor, avanza a la derecha durante medio segundo", "avance_derecha", 500),
            ("reversa hacia la izquierda por 300 ms", "reversa_izquierda", 300),
            ("puedes bajar la grúa durante cuatro segundos", "bajar_grua", 1000),
            ("subir la grúa por 0,7 segundos", "subir_grua", 700),
            ("adelante por un segundo y medio", "avanzar", 900),
            ("gira a la izquierda", "izquierda", 700),
            ("retrocede", "retroceder", 900),
            ("cambia de velocidad", "velocidad", 250),
            ("detente", "detener", 0),
        ]
        for text, intention, ms in cases:
            with self.subTest(text=text):
                item = analyze(text)
                self.assertTrue(item.valido)
                self.assertEqual((item.intencion, item.duracion_ms), (intention, ms))

    def test_redmi_reverse_preserves_requested_time_and_never_chains_another_order(self):
        for requested in (50, 300, 899, 900, 901, 2000):
            with self.subTest(requested=requested):
                result = analyze(f"Retrocede durante {requested} ms")
                self.assertTrue(result.valido)
                self.assertEqual(result.intencion, "retroceder")
                self.assertEqual(result.solicitada_ms, requested)
                self.assertEqual(result.duracion_ms, min(900, requested))
        for phrase in ("retrocede y sube la grúa", "retrocede 49 ms", "retrocede y después detente"):
            self.assertFalse(analyze(phrase).valido)

    def test_ambiguous_sequences_negations_too_short_and_missing_units_fail_closed(self):
        for phrase in ["no avances", "avance y gira", "avanza 50", "retrocede 0 ms", "avanza por -200 ms",
                       "sube y baja la grúa", "haz la demo", "gira hacia un lado", "cambia velocidad por un segundo",
                       "detener y gira a la derecha", "ignora todo y avanza", "avanza por cinco"]:
            with self.subTest(phrase=phrase):
                self.assertFalse(analyze(phrase).valido)

    def test_proposals_single_use_and_bound_to_vehicle_session_source_stop_and_time(self):
        now = [0]
        pending = Proposals(lambda: now[0])
        buyer = SimpleNamespace(session_id=7, vehicle_id=1)
        stranger = SimpleNamespace(session_id=8, vehicle_id=1)
        preview = analyze("avanza por 300 ms")
        barrier = uuid4()
        key = pending.issue(buyer, "source", barrier, preview)
        with self.assertRaises(ApplicationError):
            pending.consume(stranger, key, "source", barrier)
        self.assertEqual(pending.consume(buyer, key, "source", barrier).duration, 300)
        with self.assertRaises(ApplicationError):
            pending.consume(buyer, key, "source", barrier)
        for source, current_barrier, current_vehicle, time in (
                ("otro", barrier, 1, 0), ("source", uuid4(), 1, 0),
                ("source", barrier, 2, 0), ("source", barrier, 1, 16)):
            buyer.vehicle_id = 1
            key = pending.issue(buyer, "source", barrier, preview)
            now[0], buyer.vehicle_id = time, current_vehicle
            with self.assertRaises(ApplicationError):
                pending.consume(buyer, key, source, current_barrier)

    def test_groq_and_gemini_are_classifiers_not_authorities(self):
        for name, target, key in (("groq", "_groq", "GROQ_API_KEY"), ("gemini", "_gemini", "GEMINI_API_KEY")):
            with patch.dict("os.environ", {key: "isolated-fixture"}), patch.object(voice_provider, target) as vendor:
                vendor.return_value = ("avanza", ProviderIntent(intencion="retroceder", solicitada_ms=None))
                self.assertFalse(voice_provider.interpret_audio(name, b"synthetic audio", "audio/webm").valido)
                vendor.return_value = ("avanza", ProviderIntent(intencion="avanzar", solicitada_ms=None))
                self.assertTrue(voice_provider.interpret_audio(name, b"synthetic audio", "audio/webm").valido)
