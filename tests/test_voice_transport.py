"""Transport contract only. Paid live checks run separately from the test suite."""
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from app.errors import ApplicationError
from app.platform43 import voice_provider as voice


class VoiceTransportTests(unittest.TestCase):
    def refused(self, action, status, body=b"private-body", expected="voice_provider"):
        raw = HTTPError("https://example.invalid", status, "private-detail", {}, BytesIO(body))
        with patch.object(voice, "build_opener") as build, self.assertLogs(voice.LOG) as log:
            build.return_value.open.side_effect = raw
            with self.assertRaises(ApplicationError) as ctx:
                action()
        self.assertEqual(ctx.exception.code, expected)
        self.assertEqual(ctx.exception.status_code, 429 if status == 429 else 503)
        self.assertIsInstance(build.call_args.args[0], voice.DenyRedirect)
        call = build.return_value.open.call_args
        req = call.args[0]
        self.assertEqual(req.get_header("User-agent"), "NODE01-Lab/1.0")
        self.assertEqual(req.get_header("Accept"), "application/json")
        self.assertEqual(req.get_header("Authorization"), "Bearer private-key")
        self.assertEqual(call.kwargs["timeout"], 14)
        self.assertTrue(raw.closed)
        record = " ".join(log.output)
        self.assertIn(f"http={status}", record)
        for marker in ("private-key", "private-detail", "private-body", "private-clip", "private-text"):
            self.assertNotIn(marker, record + str(ctx.exception))
        return req, record

    def test_audio_formats_and_blocked_client_diagnostic(self):
        for mime, ext in (("audio/webm", "webm"), ("audio/wav", "wav"),
                          ("audio/ogg", "ogg"), ("audio/mp4", "m4a")):
            with self.subTest(mime=mime):
                req, log = self.refused(
                    lambda: voice._groq_transcribe(b"private-clip", mime, "private-key"),
                    403, b"error code: 1010 private-body", "voice_cliente_1010")
                self.assertEqual(req.full_url, "https://api.groq.com/openai/v1/audio/transcriptions")
                boundary = req.get_header("Content-type").split("boundary=")[1].encode()
                self.assertIn(f'filename="voz.{ext}"\r\nContent-Type: {mime}'.encode(), req.data)
                self.assertIn(b'name="language"\r\n\r\nes\r\n', req.data)
                self.assertIn(voice.GROQ_AUDIO_MODEL.encode(), req.data)
                self.assertTrue(req.data.endswith(b"private-clip\r\n--" + boundary + b"--\r\n"))
                self.assertIn("etapa=groq_transcripcion", log)
                self.assertIn("resultado=cliente_1010", log)

    def test_classifier_model_and_quota_are_distinct_from_audio(self):
        req, log = self.refused(lambda: voice._groq_classify("private-text", "private-key"),
                                429, expected="voice_quota")
        self.assertEqual(req.full_url, "https://api.groq.com/openai/v1/chat/completions")
        payload = json.loads(req.data)
        self.assertEqual(payload["model"], "openai/gpt-oss-20b")
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertEqual(payload["messages"][-1]["content"], "private-text")
        self.assertIn("etapa=groq_clasificacion", log)

    def test_http_failures_reject_without_disclosing_response(self):
        for status, reason in ((400, "solicitud"), (401, "autenticacion"), (403, "acceso"),
                               (404, "modelo"), (413, "tamano"), (415, "formato"),
                               (422, "solicitud"), (503, "http"), (302, "http")):
            with self.subTest(http=status):
                self.refused(lambda: voice._groq_classify("private-text", "private-key"),
                             status, expected="voice_" + reason)
        self.assertIsNone(voice.DenyRedirect().redirect_request(None, None, 307, "", {}, "https://example.invalid"))

    def test_network_timeout_and_invalid_json_are_not_quota(self):
        for failure, reason in ((TimeoutError("private"), "timeout"),
                                (URLError(TimeoutError("private")), "timeout"),
                                (URLError("private"), "red"), (ValueError("private"), "json")):
            with self.subTest(reason=reason), patch.object(voice, "build_opener") as opener, \
                    self.assertLogs(voice.LOG) as log, self.assertRaises(ApplicationError) as ctx:
                opener.return_value.open.side_effect = failure
                voice._groq_classify("private", "private")
            self.assertEqual(ctx.exception.code, "voice_" + reason)
            self.assertNotIn("private", str(log.output) + str(ctx.exception))

    def test_malformed_response_never_becomes_a_proposal(self):
        for invalid in (b"[]", b"invalid", b"x" * (voice.MAX_RESPONSE + 1), b"{}", b'{"choices":[]}'):
            with self.subTest(size=len(invalid)), patch.object(voice, "build_opener") as opener, \
                    self.assertLogs(voice.LOG) as log, self.assertRaises(ApplicationError) as ctx:
                response = opener.return_value.open.return_value.__enter__.return_value
                response.status = 200
                response.headers = {}
                response.read.return_value = invalid
                voice._groq_classify("private", "private")
            self.assertIn(ctx.exception.code, ("voice_json", "voice_schema"))
            self.assertNotIn("private", str(log.output) + str(ctx.exception))
