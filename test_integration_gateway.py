import os
import unittest
from unittest.mock import patch
from werkzeug.test import Client
from werkzeug.wrappers import Response
from integration_gateway import dispatcher, enabled
import app as booking

class IntegrationTests(unittest.TestCase):
    def test_disabled_default(self):
        with patch.dict(os.environ, {"VERA_INTEGRATION_ENABLED": ""}):
            self.assertFalse(enabled())

    def test_booking_legacy_contract(self):
        with patch.dict(os.environ, {"GMAIL_ACCOUNT":"sender@example.com","GMAIL_PASSWORD":"test-only","MAIL_RECEIVER":"receiver@example.com"}):
            with patch("app.smtplib.SMTP_SSL") as smtp:
                client = booking.app.test_client()
                self.assertEqual(client.get("/").status_code, 200)
                response = client.post("/submit-appointment", json={"name":"測試","phone":"123","email":"test@example.com","message":"test"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json, {"success":True,"message":"預約已成功送出！"})
                smtp.return_value.__enter__.return_value.send_message.assert_called_once()

    def test_dispatch_isolation(self):
        def booking_app(environ, start): return Response("booking")(environ, start)
        def vera_app(environ, start): return Response("vera")(environ, start)
        client = Client(dispatcher(booking_app, vera_app), Response)
        for path in ["/", "/submit-appointment", "/api-other"]:
            self.assertEqual(client.get(path).text, "booking")
        for path in ["/health","/app","/app/v3","/assets/vera-v3.js","/api/v1/work/tasks","/api/vera/airobot/generate"]:
            self.assertEqual(client.get(path).text, "vera")

    def test_three_site_booking_contract_with_and_without_vera_dispatch(self):
        # Actual public origin URLs from the three front-end repositories.
        origins = (
            ("https://www.lawfavor.com", "LawAI 諮詢測試"),
            ("https://www.cilulaw.tw", "慈律 諮詢測試"),
            ("https://www.hlaglobal.com.tw", "理然全球 諮詢測試"),
        )
        env = {"GMAIL_ACCOUNT": "sender@example.com", "GMAIL_PASSWORD": "test-only",
               "MAIL_RECEIVER": "receiver@example.com"}
        legacy_wsgi = booking.app.wsgi_app
        def fake_vera(environ, start):
            return Response("private VERA")(environ, start)
        for integrated in (False, True):
            wsgi = dispatcher(legacy_wsgi, fake_vera) if integrated else legacy_wsgi
            client = Client(wsgi, Response)
            with patch.dict(os.environ, env), patch("app.smtplib.SMTP_SSL") as smtp:
                for origin, message in origins:
                    with self.subTest(origin=origin, integrated=integrated):
                        payload = {"name": "TEST", "phone": "000000", "email": "test@example.com", "message": message}
                        preflight = client.options("/submit-appointment", headers={
                            "Origin": origin, "Access-Control-Request-Method": "POST",
                            "Access-Control-Request-Headers": "content-type"})
                        self.assertEqual(preflight.status_code, 200)
                        self.assertIn(preflight.headers.get("Access-Control-Allow-Origin"), (origin, "*"))
                        self.assertIn("POST", preflight.headers.get("Access-Control-Allow-Methods", ""))
                        self.assertIn("content-type", preflight.headers.get("Access-Control-Allow-Headers", "").lower())
                        resp = client.post("/submit-appointment", json=payload, headers={"Origin": origin})
                        self.assertEqual(resp.status_code, 200)
                        self.assertEqual(resp.json, {"success": True, "message": "預約已成功送出！"})
                        self.assertIn(resp.headers.get("Access-Control-Allow-Origin"), (origin, "*"))
                        sent = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
                        self.assertEqual(sent["To"], env["MAIL_RECEIVER"])
                        self.assertIn(message, sent.get_content())
                self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count, 3)
