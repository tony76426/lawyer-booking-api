"""Owner-authenticated AIrobot-compatible endpoint, separate from public Booking."""
import os
import requests
from flask import jsonify, request

def install_robot(app):
    from vera_app import guard, throttle
    @app.post("/api/vera/airobot/generate")
    def private_robot():
        error = guard()
        if error:
            return error
        if not throttle("integration_airobot", 20, 60):
            return jsonify(error="請求過於頻繁"), 429
        if request.content_length is None or request.content_length > 65536:
            return jsonify(error="Invalid request size"), 400
        body = request.get_json(silent=True)
        messages = body.get("messages") if isinstance(body, dict) else None
        if not isinstance(messages, list) or not 1 <= len(messages) <= 50:
            return jsonify(error="Invalid or missing messages"), 400
        for message in messages:
            if not isinstance(message, dict) or message.get("role") not in ("user", "assistant", "system", "developer") or not isinstance(message.get("content"), str):
                return jsonify(error="Invalid message"), 400
        key = os.getenv("OPENAI_API_KEY")
        model = os.getenv("VERA_INTEGRATED_ROBOT_MODEL")
        if not key or not model:
            return jsonify(error="AI Robot 尚未設定"), 503
        try:
            response = requests.post("https://api.openai.com/v1/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json={"model": model, "messages": messages, "store": False}, timeout=45)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            return jsonify(choices=[{"message": {"content": content}}])
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
            return jsonify(error="AI Robot 上游服務暫時無法使用"), 502
