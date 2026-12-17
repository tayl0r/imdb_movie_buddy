"""Reports the bot's errors to GlitchTip through sentry-sdk 2.x, scrubbed before they leave (vps DEPLOY.md § Error Tracking)."""

import re

import sentry_sdk

# A URL up to its origin (scheme, host, port), then the rest of it. The Kuma push URL carries its token in its path; a
# Slack response_url can post to a channel. Userinfo runs to the last "@" before the host, so an "@" in a password goes
# too. "\/" counts as "/", for JSON quoted inside a message. The scheme's length is capped so the scan stays linear:
# sentry-sdk 2.x doesn't truncate strings, and this runs in the thread that hit the error.
_URL = re.compile(r"([a-z][a-z0-9+.-]{0,31}:(?:\\?/){2})(?:[^\s/?#]*@)?([^\s/?#\"'<>\\]*)[^\s\"'<>]*", re.I)


def init_error_tracking(env):
    """Starts error tracking. Without GLITCHTIP_DSN it does nothing and returns False, so local runs never report."""
    if not env.get("GLITCHTIP_DSN"):
        return False
    sentry_sdk.init(
        dsn=env["GLITCHTIP_DSN"],
        environment=env.get("SENTRY_ENVIRONMENT"),
        send_default_pii=False,
        include_local_variables=False,   # frames hold the IPTorrents cookie, the ruTorrent login and the Slack tokens
        max_request_body_size="never",   # DEPLOY.md: request bodies are never read
        trace_propagation_targets=[],    # no sentry-trace or baggage header (the DSN's key) to IPTorrents, Slack or Kuma
        send_client_reports=False,       # only error reports leave
        before_send=scrub_event,         # sentry-sdk drops a report whose before_send raises
        before_send_transaction=lambda event, hint: None,   # no performance data
    )
    return True


def cut_urls(value):
    """Returns value with every URL in every string in it cut to its origin."""
    if isinstance(value, str):
        return _URL.sub(r"\1\2", value)
    if isinstance(value, dict):
        return {key: cut_urls(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [cut_urls(item) for item in value]
    return value


def scrub_event(event, hint):
    """Drops outgoing requests' query strings and fragments, then cuts every URL in the report to its origin."""
    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        data = crumb.get("data") or {}
        data.pop("http.query", None)
        data.pop("http.fragment", None)
    return cut_urls(event)
