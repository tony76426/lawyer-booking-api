"""Exercise the actual VERA app alongside Booking, with no external sends."""
import os
import unittest
from unittest.mock import patch
from flask import Flask
from werkzeug.test import Client
from werkzeug.wrappers import Response
from integration_gateway import attach_vera
import app as booking

class RealIntegrationTests(unittest.TestCase):
    def test_actual_vera_and_booking(self):
        token = "integration-test-token-not-secret"
        with patch.dict(os.environ, {"VERA_ACCESS_TOKEN": token, "OPENAI_API_KEY": "mock-only", "GMAIL_ACCOUNT":"sender@example.com", "GMAIL_PASSWORD":"test-only", "MAIL_RECEIVER":"receiver@example.com"}):
            host = Flask("test-integrated-host")
            host.wsgi_app = booking.app.wsgi_app
            attach_vera(host)
            client = Client(host.wsgi_app, Response)
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/health").json["status"], "ok")
            for path in ("/app", "/app/v3", "/assets/vera-cloud.js", "/assets/vera-v3.js", "/assets/vera-v3.css", "/assets/vera-backup.mjs"):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertGreater(len(response.data), 0, path)
            self.assertEqual(client.post("/api/status").status_code, 401)
            self.assertTrue(client.post("/api/status", headers={"Authorization":"Bearer "+token}).json["configured"])
            with patch("app.smtplib.SMTP_SSL") as smtp:
                for origin in ("https://www.lawfavor.com", "https://www.cilulaw.tw", "https://www.hlaglobal.com.tw"):
                    response = client.post("/submit-appointment", json={"name":"TEST","phone":"000000","email":"test@example.com","message":"integration test"}, headers={"Origin":origin})
                    self.assertEqual(response.status_code, 200)
                    self.assertTrue(response.json["success"])
                    self.assertIn(response.headers.get("Access-Control-Allow-Origin"), (origin, "*"))
                self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count, 3)
