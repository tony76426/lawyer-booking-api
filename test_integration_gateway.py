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
