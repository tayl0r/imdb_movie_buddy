"""Reports the bot's errors to GlitchTip through sentry-sdk 2.x, scrubbed before they leave (vps DEPLOY.md § Error Tracking)."""

import re

import sentry_sdk

# A URL as (scheme://, host:port) plus the rest, which is dropped: Kuma push URLs carry a token in the path, and
# response_urls can post to a channel. Userinfo runs to the last "@", so an "@" in a password goes too. "\/" is accepted
# for JSON-escaped URLs. The scheme is capped to keep the scan linear (sentry-sdk 2.x doesn't truncate strings).
_URL = re.compile(r"([a-z][a-z0-9+.-]{0,31}:(?:\\?/){2})(?:[^\s/?#]*@)?([^\s/?#\"'<>\\]*)[^\s\"'<>]*", re.I)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def init_error_tracking(env):
    """Returns False, doing nothing, without GLITCHTIP_DSN."""
    if not env.get("GLITCHTIP_DSN"):
        return False
    sentry_sdk.init(
        dsn=env["GLITCHTIP_DSN"],
        environment="development" if env.get("DEPLOY_ENV") == "development" else "production",
        send_default_pii=False,
        include_local_variables=False,   # frames hold the IPTorrents cookie, the ruTorrent login and the Slack tokens
        max_request_body_size="never",   # DEPLOY.md: request bodies are never read
        trace_propagation_targets=[],    # no sentry-trace or baggage header (the DSN's key) to IPTorrents, Slack or Kuma
        send_client_reports=False,
        before_send=scrub_event,         # sentry-sdk drops a report whose before_send raises
        before_send_transaction=lambda event, hint: None,   # no performance data
    )
    return True


def cut_urls(value):
    if isinstance(value, str):
        return _URL.sub(r"\1\2", value)
    if isinstance(value, dict):
        return {key: cut_urls(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [cut_urls(item) for item in value]
    return value


def scrub_event(event, hint):
    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        data = crumb.get("data") or {}
        data.pop("http.query", None)
        data.pop("http.fragment", None)
    event = cut_urls(event)
    logentry = event.get("logentry")
    if logentry and not event.get("exception"):
        # GlitchTip groups by fingerprint: masking ids (e.g. socket-mode session ids) keeps repeated log lines in one issue.
        event["fingerprint"] = [event.get("logger") or "", _UUID.sub("<id>", logentry.get("message") or "")]
    return event
