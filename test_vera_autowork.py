"""Isolated tests for the opt-in VERA execution candidate. No live APIs."""
import hashlib
import json
import logging
import os
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
import test_vera_work
from vera_autowork import enqueue_result, process_once, notify_once, public_scope
from vera_work import cipher, seal, work_db


class AutoWorkTest(unittest.TestCase):
    def setUp(self):
        test_vera_work.WorkTest.setUp(self)
        self.path = "/api/v1/secretary"
        self.source_path = "/api/v1/work"
        self.env = patch.dict(os.environ, {"VERA_AUTOWORK_ENABLED": "true"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def submit(self, project="旅遊規劃", title="野柳公開旅遊規劃"):
        response = self.client.post(self.source_path + "/tasks", headers=self.source,
            json={"source_id": "public:" + str(uuid4()), "title": title,
                  "project": project, "brief": "只整理公開景點資料"})
        self.assertEqual(response.status_code, 201)
        return response.json

    def policy(self, enabled, web_search=False, notify=False):
        return self.client.put(self.path + "/auto-work/policy", headers=self.auth,
            json={"enabled": enabled, "web_search": web_search, "notify": notify,
                  "device_id": self.device})

    def result(self, task, instruction):
        with work_db() as db:
            key = cipher()
            now = int(time.time())
            result_id = str(uuid4())
            db.execute("INSERT INTO vera_work_calls "
                       "(id,event,task,deliver,created,next_at,state,body,outcome) "
                       "VALUES(?,NULL,?,1,?,?,'ready',?,?)",
                       (result_id, task["id"], now, now,
                        seal(key, {"topic": "公開旅遊", "rows": []}),
                        seal(key, {"summary": "", "decisions": [], "instructions": []})))
            cursor = db.execute("INSERT INTO vera_work_results(task,call,created,body) "
                "VALUES(?,?,?,?) RETURNING cursor",
                (task["id"], result_id, now, seal(key,
                    {"status": "awaiting_chatgpt", "decisions": [], "instructions": [instruction]}))).fetchone()[0]
            added = enqueue_result(db, task["id"], cursor, [instruction], now)
        return cursor, added

    def test_default_off_and_source_cannot_change_owner_policy(self):
        self.assertFalse(self.client.get(self.path + "/auto-work/policy", headers=self.auth)
                         .json["enabled"])
        self.assertEqual(self.client.get(self.path + "/auto-work/jobs").status_code, 401)
        self.assertEqual(self.client.put(self.path + "/auto-work/policy",
            headers=self.source, json={"enabled":True,"web_search":False,"notify":False,
                                       "device_id":self.device}).status_code, 401)
        task = self.submit()
        self.assertFalse(self.result(task, "整理野柳公開景點")[1])
        self.assertFalse(process_once(logging.getLogger("vera-test")))

    def test_queued_job_public_research_and_idempotent(self):
        self.assertEqual(self.policy(True, True).status_code, 200)
        task = self.submit()
        cursor, created = self.result(task, "研究野柳地質公園的開放資訊")
        self.assertTrue(created)
        with work_db() as db:
            self.assertFalse(enqueue_result(db, task["id"], cursor,
                                           ["研究野柳地質公園的開放資訊"], int(time.time())))
        response = Mock()
        response.ok = True
        response.raise_for_status.return_value = None
        response.json.return_value = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": "公開景點行程草稿",
             "annotations":[{"type":"url_citation","url":"https://example.org/public-info"}]}]}]}
        with patch("vera_autowork.requests.post", return_value=response) as http:
            self.assertTrue(process_once(logging.getLogger("vera-test")))
            self.assertFalse(process_once(logging.getLogger("vera-test")))
        body = http.call_args.kwargs["json"]
        self.assertEqual(body["tools"], [{"type": "web_search"}])
        self.assertFalse(body["store"])
        self.assertNotIn("只整理公開景點資料", body["input"])
        data = self.client.get(self.path + "/auto-work/jobs", headers=self.auth).json
        self.assertEqual(data["jobs"][0]["state"], "done")
        self.assertEqual(data["jobs"][0]["result"]["sources"], ["https://example.org/public-info"])
        self.assertNotIn("rows", json.dumps(data, ensure_ascii=False))

    def test_sensitive_or_unsupported_source_never_sent_to_ai(self):
        self.assertEqual(self.policy(True, True).status_code, 200)
        unsafe = self.submit(title="請整理律師客戶案件")
        cursor, added = self.result(unsafe, "把客戶身分證資料提供出去")
        self.assertTrue(added)
        with patch("vera_autowork.requests.post") as http:
            self.assertTrue(process_once(logging.getLogger("vera-test")))
            http.assert_not_called()
        data = self.client.get(self.path + "/auto-work/jobs", headers=self.auth).json
        self.assertEqual(data["jobs"][0]["state"], "needs_review")
        self.assertFalse(public_scope({"project": "工作", "title": "一般任務"}, ["整理報告"]))

    def test_explicit_local_import_is_idempotent_and_no_silent_upload(self):
        task = self.submit()
        self.assertEqual(len(self.client.get(self.path + "/tasks", headers=self.auth).json["tasks"]), 1)
        data = {"device_id": self.device, "tasks": [{
            "local_id": str(uuid4()), "title": "本機待辦測試", "priority": "normal",
            "due_at": None}]}
        route = self.path + "/tasks/import"
        self.assertEqual(self.client.post(route, json=data).status_code, 401)
        first = self.client.post(route, json=data, headers=self.auth)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json["items"][0]["created"])
        again = self.client.post(route, json=data, headers=self.auth)
        self.assertFalse(again.json["items"][0]["created"])
        self.assertEqual(first.json["items"][0]["task_id"], again.json["items"][0]["task_id"])
        titles = [x["title"] for x in self.client.get(self.path + "/tasks", headers=self.auth).json["tasks"]]
        self.assertIn("本機待辦測試", titles)
        self.assertEqual(self.client.post(route, json={**data, "tasks": data["tasks"] * 2},
                                         headers=self.auth).status_code, 400)

    def test_work_done_notification_contains_no_sensitive_content(self):
        test_vera_work.WorkTest.enroll(self)
        self.assertEqual(self.policy(True, False, True).status_code, 200)
        task = self.submit()
        self.result(task, "整理野柳公開景點資訊")
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": "景點研究結果", "annotations": []}]}]}
        with patch("vera_autowork.requests.post", return_value=response):
            self.assertTrue(process_once(logging.getLogger("vera-test")))
        with patch("vera_autowork.credentials_configured", return_value=True), \
             patch("vera_autowork.send_fcm") as sender:
            self.assertTrue(notify_once(logging.getLogger("vera-test")))
            self.assertFalse(notify_once(logging.getLogger("vera-test")))
            content = sender.call_args.args[1]
            self.assertEqual(content["type"], "vera_work_done")
            self.assertNotIn("野柳", str(content))
            self.assertEqual(sender.call_args.kwargs["ttl_seconds"], 86400)

    def test_kill_switch_blocks_model_and_notifications(self):
        self.assertEqual(self.policy(True, True).status_code, 200)
        task = self.submit()
        self.result(task, "整理公開景點資訊")
        with patch.dict(os.environ, {"VERA_AUTOWORK_ENABLED": "false"}), \
             patch("vera_autowork.requests.post") as http:
            self.assertFalse(process_once(logging.getLogger("vera-test")))
            self.assertFalse(notify_once(logging.getLogger("vera-test")))
            http.assert_not_called()


if __name__ == "__main__":
    unittest.main()
