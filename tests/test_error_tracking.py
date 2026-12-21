"""The leak test (vps DEPLOY.md § Error Tracking): slack_bot.py's own handlers, on a real slack_bolt App, raise into the
bot's error handler, and a local stand-in for GlitchTip is checked for secrets. The fake secrets are made at run time
because sentry-sdk copies source lines into reports. Nothing here connects beyond 127.0.0.1.
"""

import gzip
import http.server
import importlib
import json
import logging
import secrets
import sys
import threading
import time
import unittest
import urllib.request
import uuid
from unittest import mock

import sentry_sdk
from sentry_sdk.envelope import Envelope
from slack_bolt import App, BoltRequest
from slack_sdk import WebClient

import error_tracking

LOCAL = "127.0.0.1"
refused = []
before_scrub = []   # each report as sentry-sdk recorded it, before error_tracking's scrub


def fake(label):
    return f"{label}{secrets.token_hex(8)}"


def _refuse_non_local(event, args):
    """An audit hook: a test that reaches beyond LOCAL fails, rather than sending the bot's real traffic out."""
    if event == "socket.getaddrinfo":
        host = args[0]
    elif event == "socket.connect" and isinstance(args[1], tuple):
        host = args[1][0]
    else:
        return
    if host != LOCAL:
        refused.append(f"{event} {host}")
        raise ConnectionRefusedError(f"the leak test refuses connections beyond {LOCAL}: {host}")


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Records each request and answers {"ok": true}: enough for Slack's API, a response_url, Kuma and GlitchTip."""

    def _record(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests.append((self.headers, body))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    do_GET = do_POST = _record

    def log_message(self, *args):
        pass


def _serve():
    server = http.server.ThreadingHTTPServer((LOCAL, 0), _Recorder)
    server.requests = []
    server.origin = f"http://{LOCAL}:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def setUpModule():
    global glitchtip, world, slack_bot, bot_token
    sys.addaudithook(_refuse_non_local)   # can't be removed: it holds for the rest of this process
    glitchtip, world = _serve(), _serve()   # world: Slack's API, response_urls and Kuma
    bot_token = fake("xoxb-")
    client = WebClient(token=bot_token, base_url=f"{world.origin}/api/")

    def local_app(**kwargs):
        """A real App on the local Slack, whose dispatch runs the listener (and the error handler) before it returns."""
        assert sentry_sdk.get_client().is_active(), "slack_bot must start error tracking before App()"
        return App(client=client, token_verification_enabled=False, process_before_response=True)

    # The bot starts tracking at import, as in production. The patched load_env returns only this env, so a checkout's
    # .env never loads.
    env = {"GLITCHTIP_DSN": f"http://public@{LOCAL}:{glitchtip.server_address[1]}/1", "DEPLOY_ENV": "development"}
    with mock.patch("env_utils.load_env", return_value=env), mock.patch("slack_bolt.App", side_effect=local_app):
        slack_bot = importlib.import_module("slack_bot")
    sentry_sdk.get_global_scope().add_event_processor(
        lambda event, hint: before_scrub.append(json.dumps(event, default=str)) or event)


def tearDownModule():
    sentry_sdk.get_client().close(timeout=5)
    for server in (glitchtip, world):
        server.shutdown()


def message_body(text, token):
    return {"token": token, "team_id": "T1", "api_app_id": "A1", "type": "event_callback", "event_id": "Ev1",
            "event_time": 1, "authorizations": [{"team_id": "T1", "user_id": "UB", "is_bot": True}],
            "event": {"type": "message", "channel_type": "im", "user": "U1", "text": text, "channel": "D1",
                      "ts": "1.1"}}


def action_body(value, response_url, token):
    return {"type": "block_actions", "token": token, "team": {"id": "T1"}, "user": {"id": "U1"},
            "api_app_id": "A1", "channel": {"id": "D1"}, "response_url": response_url, "trigger_id": "t1",
            "actions": [{"action_id": "confirm_download", "block_id": "b1", "type": "button", "value": value,
                         "action_ts": "1"}]}


class ErrorReportTest(unittest.TestCase):
    def setUp(self):
        sentry_sdk.get_isolation_scope().clear_breadcrumbs()
        self.sent_from, self.world_from, self.recorded_from = len(glitchtip.requests), len(world.requests), len(before_scrub)

    def dispatch(self, body):
        slack_bot.app.dispatch(BoltRequest(body=body, mode="socket_mode"))
        sentry_sdk.flush(timeout=5)

    def received(self):
        items = []
        for headers, body in glitchtip.requests[self.sent_from:]:
            if headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            else:
                self.assertIsNone(headers.get("Content-Encoding"), "an encoding this test can't read")
            items += [(item.type, item.payload.get_bytes().decode()) for item in Envelope.deserialize(body).items]
        return items

    def assert_clean_report(self, secret_values, recorded_secret):
        items = self.received()
        self.assertEqual([kind for kind, _ in items], ["event"], "only one error report leaves")
        sent = items[0][1]
        for value in secret_values + [bot_token]:
            self.assertNotIn(value, sent)
        self.assertIn(recorded_secret, "".join(before_scrub[self.recorded_from:]), "the SDK recorded it: not vacuous")
        for headers, _ in world.requests[self.world_from:]:
            self.assertNotIn("sentry-trace", headers)
            self.assertNotIn("baggage", headers)
        self.assertEqual(refused, [])
        report = json.loads(sent)
        self.assertEqual(report["environment"], "development")
        self.assertTrue(report["logentry"]["message"].startswith("Unhandled listener error: "))
        frames = report["exception"]["values"][-1]["stacktrace"]["frames"]
        self.assertTrue(frames)
        self.assertFalse([frame for frame in frames if "vars" in frame], "no frame variables")
        self.assertNotIn("fingerprint", report, "an error keeps GlitchTip's own grouping")
        return report

    def assert_crumb_cut_to_origin(self, report):
        crumbs = [crumb["data"] for crumb in report["breadcrumbs"]["values"] if crumb.get("category") == "httplib"]
        self.assertIn(world.origin, [data["url"] for data in crumbs])
        self.assertFalse([data for data in crumbs if "http.query" in data or "http.fragment" in data])

    def test_dm_listener_error(self):
        cookie, push_token, query, path, password, escaped, title, token = (
            fake(label) for label in ("cookie", "push", "query", "path", "pass", "escaped", "title", "verification"))
        userinfo = f"user:p@{password}"   # an unencoded "@" in a password: all of it goes

        def failing_search(movie_name, year):
            COOKIE = cookie  # a frame local the report must not carry
            urllib.request.urlopen(f"{world.origin}/api/push/{push_token}?status=up&msg={query}", timeout=5).read()
            raise RuntimeError(f"HTTP 403 from http://{userinfo}@{LOCAL}:{world.server_address[1]}/{path}#{query} "
                               f'with {{"response_url":"https:\\/\\/{LOCAL}\\/{escaped}"}}')   # JSON, as Slack escapes it

        with mock.patch.object(slack_bot, "search_torrents", failing_search):
            self.dispatch(message_body(f"movie {title}", token))

        report = self.assert_clean_report([cookie, push_token, query, path, password, escaped, title, token], push_token)
        self.assertEqual(report["logentry"]["message"],
                         f'Unhandled listener error: HTTP 403 from {world.origin} with {{"response_url":"https:\\/\\/{LOCAL}"}}')
        self.assert_crumb_cut_to_origin(report)

    def test_button_listener_error(self):
        response_path, title, token = fake("response"), fake("title"), fake("verification")
        value = json.dumps({"dp": "/download/1", "name": title, "movie": title, "year": ""})

        def failing_download(*args):
            raise RuntimeError("upload failed")

        with mock.patch.object(slack_bot, "do_download_and_upload", failing_download):
            self.dispatch(action_body(value, f"{world.origin}/actions/T1/{response_path}", token))

        report = self.assert_clean_report([response_path, token], response_path)
        self.assert_crumb_cut_to_origin(report)

    def test_report_whose_scrub_raises_is_dropped(self):
        marker = fake("dropped")
        with mock.patch.object(error_tracking, "cut_urls", side_effect=RuntimeError("scrub failed")):
            sentry_sdk.capture_message(marker)
            sentry_sdk.flush(timeout=5)
        self.assertIn(marker, "".join(before_scrub[self.recorded_from:]), "the SDK recorded it: not vacuous")
        self.assertEqual(glitchtip.requests[self.sent_from:], [], "nothing left: no report, no client report")

    def test_log_lines_differing_by_an_id_group_as_one(self):
        for _ in range(2):
            logging.getLogger("slack_sdk.socket_mode").error(
                f"on_error invoked (session id: {uuid.uuid4()}, error: BrokenPipeError, message: [Errno 32] Broken pipe)")
        sentry_sdk.flush(timeout=5)
        reports = [json.loads(payload) for kind, payload in self.received() if kind == "event"]
        self.assertEqual([report["fingerprint"] for report in reports], 2 * [[
            "slack_sdk.socket_mode",
            "on_error invoked (session id: <id>, error: BrokenPipeError, message: [Errno 32] Broken pipe)"]])

    def test_only_exactly_development_is_dev(self):
        for env, label in (({"DEPLOY_ENV": "development"}, "development"), ({}, "production"),
                           ({"DEPLOY_ENV": "Development"}, "production"), ({"DEPLOY_ENV": " development "}, "production")):
            with self.subTest(env=env), mock.patch.object(sentry_sdk, "init") as init:
                error_tracking.init_error_tracking({"GLITCHTIP_DSN": "unused", **env})
                self.assertEqual(init.call_args.kwargs["environment"], label)

    def test_scrub_stays_fast_on_a_long_string(self):
        # sentry-sdk 2.x sends strings whole, and the scrub runs in the listener's thread: it mustn't stall on one.
        started = time.perf_counter()
        error_tracking.cut_urls("a." * 25_000)
        self.assertLess(time.perf_counter() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
