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

    def test_latest_apk_uses_the_newest_official_build(self):
        import vera_app

        asset_names = ("VERA-Nexus.apk", "VERA-Nexus.apk.sha256", "vera-release.json")

        def release(version, run, attempt, *, assets=asset_names, draft=False, prerelease=False):
            return {
                "tag_name": f"vera-nexus-v{version}-fcm-{run}-r{attempt}",
                "body": "Firebase client config embedded.",
                "draft": draft,
                "prerelease": prerelease,
                "assets": [{"name": name} for name in assets],
            }

        legacy = release("0.2.1", 26, 2, assets=("VERA-Nexus.apk",), prerelease=True)
        draft = release("0.4.0", 46, 1, draft=True)
        prerelease = release("0.4.0", 45, 1, prerelease=True)
        missing_manifest = release("0.4.0", 44, 1, assets=("VERA-Nexus.apk",))
        official = release("0.3.6", 43, 2)
        for releases, expected in (
            ([missing_manifest, draft, legacy, prerelease], legacy),
            ([release("0.3.6", 43, 1), legacy, draft, official], official),
        ):
            with self.subTest(expected=expected["tag_name"]), patch.object(vera_app, "_apk_release", (0, None)), \
                    patch.object(vera_app.requests, "get") as github:
                github.return_value.json.return_value = releases
                result = vera_app.app.test_client().get("/api/apk/latest")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json["tag"], expected["tag_name"])
                self.assertTrue(result.json["url"].endswith("/" + expected["tag_name"] + "/VERA-Nexus.apk"))
