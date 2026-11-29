"""AI assistant against a fake Ollama server (no model, GPU or internet needed)."""

import http.server
import json
import threading
import time

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import AIExplanation, TestResult, TestRun
from app.services import ai_assistant
from tests.helpers import CSRF_TOKEN

EXPLANATION = {
    "cause": "Product 9999 does not exist, so the API answers 404.",
    "fix": "Use an existing product id in the test, or expect 404.",
    "next_check": "List the products to find a valid id.",
}


class FakeOllama(http.server.BaseHTTPRequestHandler):
    state: dict = {}

    def _send(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        state = self.state
        if self.path == "/api/version":
            self._send({"version": state["version"]})
        elif self.path == "/api/tags":
            self._send({"models": [{"name": name} for name in state["models"]]})
        elif self.path == "/api/ps":
            self._send({"models": [{"name": "qwen3.5:4b", "size": 3400, "size_vram": 3400}]})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        self.state["requests"].append(json.loads(self.rfile.read(length)))
        time.sleep(self.state["delay"])
        self._send({"message": {"role": "assistant", "content": json.dumps(self.state["answer"])}})

    def log_message(self, *args):
        pass


@pytest.fixture
def ollama():
    state = {"version": "0.40.19", "models": ["qwen3.5:4b"], "answer": EXPLANATION, "delay": 0, "requests": []}
    handler = type("Handler", (FakeOllama,), {"state": state})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def ai_on(app, ollama):
    app.config.update(AI_ENABLED=True, AI_BASE_URL=ollama["url"], AI_MODEL="qwen3.5:4b", AI_TIMEOUT_SECONDS=10)
    ai_assistant._status_cache.clear()
    yield ollama
    ai_assistant._status_cache.clear()


def failing_result(app, csrf_client, mock_url, **extra):
    """Run a Quick test that fails (404 instead of 200) and return the stored result id."""
    data = {
        "csrf_token": CSRF_TOKEN,
        "source": "full",
        "action": "run",
        "method": "GET",
        "url": f"{mock_url}/products/9999",
        "check_status": "on",
        "status": "200",
        "follow_redirects": "on",
        "repeat": "1",
        "body_mode": "none",
        "auth_type": "none",
        **extra,
    }
    csrf_client.post("/quick-test", data=data)
    with app.app_context():
        return db.session.scalars(select(TestResult).order_by(TestResult.id.desc())).first().id


# -- status -----------------------------------------------------------------------------


def test_status_ready_on_gpu(app, ai_on):
    current = ai_assistant.status(app.config, fresh=True)
    assert current.ready and current.processor == "GPU" and current.label == "GPU"


@pytest.mark.parametrize(
    "change, message",
    [({"version": "0.30.7"}, "too old"), ({"models": ["llama3.2:3b"]}, "ollama pull qwen3.5:4b")],
)
def test_status_explains_what_is_missing(app, ai_on, change, message):
    ai_on.update(change)
    current = ai_assistant.status(app.config, fresh=True)
    assert not current.ready and message in current.message and current.label == "offline"


def test_status_when_ollama_is_down(app):
    app.config.update(AI_ENABLED=True, AI_BASE_URL="http://127.0.0.1:9")
    ai_assistant._status_cache.clear()
    current = ai_assistant.status(app.config, fresh=True)
    assert not current.reachable and "not reachable" in current.message
    ai_assistant._status_cache.clear()


def test_ai_off_by_default_shows_nothing(app, csrf_client, mock_url):
    result_id = failing_result(app, csrf_client, mock_url)
    html = csrf_client.get("/runs/1").get_data(as_text=True)
    assert "Explain this failure" not in html and "ai-pill" not in html
    response = csrf_client.post(
        f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN}, headers={"Accept": "application/json"}
    )
    assert response.status_code == 503 and "APITF_AI_ENABLED" in response.get_json()["error"]["message"]


# -- explain ----------------------------------------------------------------------------


def test_explain_a_failure_and_reuse_the_answer(app, csrf_client, mock_url, ai_on):
    result_id = failing_result(app, csrf_client, mock_url)
    assert "Explain this failure" in csrf_client.get("/runs/1").get_data(as_text=True)
    headers = {"Accept": "application/json"}
    first = csrf_client.post(f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN}, headers=headers)
    assert first.status_code == 200 and first.get_json()["cause"] == EXPLANATION["cause"]
    again = csrf_client.post(f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN}, headers=headers)
    assert again.get_json()["fix"] == EXPLANATION["fix"]
    assert len(ai_on["requests"]) == 1  # the stored answer is reused

    sent = ai_on["requests"][0]
    assert sent["model"] == "qwen3.5:4b" and sent["think"] is False and sent["stream"] is False
    assert sent["format"]["required"] == ["cause", "fix", "next_check"]
    assert sent["options"]["num_ctx"] == 8192 and sent["options"]["temperature"] == 0
    facts = json.loads(sent["messages"][1]["content"])
    assert facts["failed_checks"][0]["expected"] == 200 and facts["failed_checks"][0]["actual"] == 404
    html = csrf_client.get("/runs/1").get_data(as_text=True)
    assert "AI explanation" in html and "Product 9999 does not exist" in html


def test_secrets_never_reach_the_model(app, csrf_client, mock_url, ai_on):
    secret = "one-time-token-77aa"
    result_id = failing_result(app, csrf_client, mock_url, auth_type="bearer", auth_token=secret)
    csrf_client.post(
        f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN}, headers={"Accept": "application/json"}
    )
    sent = json.dumps(ai_on["requests"][0])
    assert secret not in sent and "[REDACTED]" in sent


def test_plain_form_submit_redirects_back_to_the_result(app, csrf_client, mock_url, ai_on):
    result_id = failing_result(app, csrf_client, mock_url)
    response = csrf_client.post(f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN})
    assert response.status_code == 302 and response.headers["Location"].endswith("/runs/1#result-1")


def test_model_output_is_shown_as_text_never_as_html(app, csrf_client, mock_url, ai_on):
    ai_on["answer"] = {**EXPLANATION, "cause": '<img src=x onerror="alert(1)"> injected'}
    result_id = failing_result(app, csrf_client, mock_url)
    csrf_client.post(f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN})
    html = csrf_client.get("/runs/1").get_data(as_text=True)
    assert "&lt;img src=x" in html and '<img src=x onerror="alert(1)">' not in html


def test_passed_results_are_not_explained(app, csrf_client, mock_url, ai_on):
    data = {"csrf_token": CSRF_TOKEN, "method": "GET", "url": f"{mock_url}/health"}
    csrf_client.post("/quick-test", data=data)
    with app.app_context():
        result_id = db.session.scalar(select(TestResult.id))
    response = csrf_client.post(
        f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN}, headers={"Accept": "application/json"}
    )
    assert response.status_code == 503 and "Only failed" in response.get_json()["error"]["message"]


def test_explain_requires_csrf(client):
    assert client.post("/results/1/explain").status_code == 400


def test_explanations_are_deleted_with_their_run(app, csrf_client, mock_url, ai_on):
    result_id = failing_result(app, csrf_client, mock_url)
    csrf_client.post(f"/results/{result_id}/explain", data={"csrf_token": CSRF_TOKEN})
    with app.app_context():
        db.session.delete(db.session.get(TestRun, 1))
        db.session.commit()
        assert db.session.scalar(select(AIExplanation)) is None


# -- limits -----------------------------------------------------------------------------


def test_busy_and_timeout_give_clear_messages(app, ai_on):
    client = ai_assistant.OllamaClient(ai_on["url"], "qwen3.5:4b", timeout=0.3)
    with ai_assistant._lock:
        with pytest.raises(ai_assistant.AIUnavailable, match="busy"):
            client.chat("s", "u", {"type": "object"})
    ai_on["delay"] = 1
    with pytest.raises(ai_assistant.AIUnavailable, match="did not answer within"):
        client.chat("s", "u", {"type": "object"})


# -- describe in English (Quick test) ---------------------------------------------------


def test_draft_fills_the_checklist_without_running(app, csrf_client, mock_url, ai_on):
    ai_on["answer"] = {
        "status": "2xx",
        "max_ms": 500,
        "contains": "ok",
        "not_contains": None,
        "header_name": "bad header!",  # not a valid header name: dropped
        "header_contains": "x",
        "json_fields": {"status": "ok"},
        "explanation": "Status 2xx within 500 ms, body mentions ok.",
    }
    data = {
        "csrf_token": CSRF_TOKEN,
        "source": "full",
        "action": "ai-draft",
        "method": "GET",
        "url": f"{mock_url}/health",
        "ai_description": "returns success within half a second and says ok",
    }
    html = csrf_client.post("/quick-test", data=data).get_data(as_text=True)
    assert "The AI suggested the checks below" in html and "nothing has been sent yet" in html
    assert 'name="check_time" value="on" checked' in html and 'name="time_ms" value="500"' in html
    assert 'name="check_contains" value="on" checked' in html
    assert 'name="check_header" value="on" checked' not in html
    assert "&#34;status&#34;: &#34;ok&#34;" in html
    with app.app_context():
        assert db.session.scalar(select(TestRun)) is None  # nothing was run
    assert json.loads(ai_on["requests"][0]["messages"][1]["content"])["description"].startswith("returns success")


def test_draft_uses_the_last_response_as_context(app, csrf_client, mock_url, ai_on):
    ai_on["answer"] = {
        "status": "200",
        "explanation": "ok",
        **dict.fromkeys(["max_ms", "contains", "not_contains", "header_name", "header_contains", "json_fields"]),
    }
    failing_result(app, csrf_client, mock_url)
    data = {
        "csrf_token": CSRF_TOKEN,
        "source": "full",
        "action": "ai-draft",
        "method": "GET",
        "url": f"{mock_url}/products/9999",
        "ai_description": "expect not found",
        "last_run_id": "1",
    }
    csrf_client.post("/quick-test", data=data)
    sample = json.loads(ai_on["requests"][-1]["messages"][1]["content"])["sample_response"]
    assert sample["status"] == 404


def test_draft_values_are_checked_not_trusted():
    values = ai_assistant.draft_to_form_values(
        {
            "status": "abc",
            "max_ms": -5,
            "contains": "  ",
            "header_name": "X-Id",
            "header_contains": None,
            "json_fields": [],
            "explanation": "x" * 1000,
        }
    )
    assert "check_status" not in values and "check_time" not in values and "check_contains" not in values
    assert values["check_header"] == "on" and values["header_name"] == "X-Id"
    assert "check_fields" not in values and len(values["ai_note"]) <= 300


def test_settings_page_shows_ai_status(app, client, ai_on):
    html = client.get("/settings").get_data(as_text=True)
    assert "AI assistant" in html and "version 0.40.19" in html and "loaded on the <strong>GPU</strong>" in html
    assert "AI: GPU" in html  # top bar pill


def test_drafted_field_checks_are_normalized_or_dropped():
    cleaned = ai_assistant.clean_json_fields(
        {
            "id": {"eq": 1},  # alias -> equals
            "price": {">": 0},  # alias -> gt
            "name": {"exists": True},
            "tags": ["a"],  # literal value: kept
            "weird": {"approximately": 3},  # unknown operator: dropped
            "bad[path": 1,  # invalid path: dropped
            "count": {"gt": "many"},  # invalid operator value: dropped
        }
    )
    assert cleaned == {"id": {"equals": 1}, "price": {"gt": 0}, "name": {"exists": True}, "tags": ["a"]}
    assert ai_assistant.clean_json_fields("not an object") == {}


def test_explain_prompt_tells_the_model_who_blocked_the_request():
    assert "the API never received it" in ai_assistant.EXPLAIN_SYSTEM
    assert "HOST_NOT_ALLOWED" in ai_assistant.EXPLAIN_SYSTEM
    assert "never a body text check" in ai_assistant.DRAFT_SYSTEM
