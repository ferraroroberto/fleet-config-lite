"""Send a file to the owner's chat view from any agent session opened in app-launcher-lite.

Claude has a native `SendUserFile` tool; Copilot, Codex and Pi do not, but every one of
them can run a shell command. This script POSTs a path to the launcher's loopback-only
outbox endpoint for the caller's own session (or, inside a scheduled launcher Job with no
session, for the Job's own running run) and prints exactly one result line:

    SENT=<entry id>            exit 0 -- the launcher accepted and stored the file
    REFUSED=<reason>: <msg>    exit 1 -- the launcher answered and said no
    UNAVAILABLE=<reason>       exit 2 -- no answer, so nothing is known to be sent

The launcher owns every rule about the file (allowed roots, size, type, content sniffing);
this script passes the path through and relays the reason. A reply it cannot read as an
accepted entry is `UNAVAILABLE`, never `SENT`; a timeout is `UNAVAILABLE` too, because the
launcher may or may not have stored the file.

Usage:
    <this checkout>/.venv/Scripts/python.exe skills/_lib/send_file.py <path> [--caption "..."]

Needs `APP_LAUNCHER_SESSION_ID` (set in every session the launcher spawns) or, in a Job,
`APP_LAUNCHER_JOB_ID` plus `APP_LAUNCHER_JOB_RUN_ID`; a session id wins when both are
present. Never send secrets, or anything bound for a forge.

The launcher's webapp port is read from the file `FLEET_LITE_CONFIG` names, else from the
`config/config.json` of the `app-launcher-lite` checkout that `fleet_paths.repo` resolves
(`FLEET_ROOT`, then `~/.fleet/fleet.toml`, then the folder holding this checkout), else the
default port. The port may serve HTTPS (a self-signed certificate) or plain HTTP, so the scheme is
asked of the port itself with one plaintext probe; certificate checks are off only because
the host is asserted to be loopback before anything is sent. stdlib only.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import fleet_paths

EXIT_SENT, EXIT_REFUSED, EXIT_UNAVAILABLE = 0, 1, 2
# A file is copied into the outbox before the launcher answers.
SEND_TIMEOUT = 30.0
# A refused loopback connect costs Windows about 2 s before it reports, so the probe waits longer than that.
PROBE_TIMEOUT = 5.0
# 503 from the launcher: the session-host, which knows the live sessions, is down.
SESSION_HOST_UNREACHABLE = "session_host_unreachable"
SESSION_ID_ENV_VAR = "APP_LAUNCHER_SESSION_ID"
# The launcher's Job executor stamps these on a running Job's child, so it can address its own run.
JOB_ID_ENV_VAR = "APP_LAUNCHER_JOB_ID"
JOB_RUN_ID_ENV_VAR = "APP_LAUNCHER_JOB_RUN_ID"
CONFIG_ENV = "FLEET_LITE_CONFIG"
LAUNCHER_REPO = "app-launcher-lite"
# port-host-exempt: app-launcher-lite's shipped default; this stdlib helper cannot import its config module
DEFAULT_WEBAPP_PORT = 8465
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
_PROBE = b"HEAD / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n"


def _port_from_config(path: Path) -> Optional[int]:
    """`webapp.port` from a launcher config file, or None when it is missing or unusable."""
    try:
        section = json.loads(path.read_text(encoding="utf-8-sig")).get("webapp")
        port = int(section["port"])
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return None
    return port if 1 <= port <= 65535 else None


def _launcher_config() -> Optional[Path]:
    """The `config/config.json` of the resolved `app-launcher-lite` checkout, or None when it is unknown."""
    launcher = fleet_paths.repo(LAUNCHER_REPO)
    return launcher.path / "config" / "config.json" if launcher.path else None


def launcher_base_url(env: Optional[Mapping[str, str]] = None) -> str:
    """Loopback URL of app-launcher-lite's webapp; the scheme is only a hint (`resolve_scheme`)."""
    source = os.environ if env is None else env
    override = (source.get(CONFIG_ENV) or "").strip()
    config = Path(override) if override else _launcher_config()
    port = _port_from_config(config) if config else None
    port = port or DEFAULT_WEBAPP_PORT
    return f"http://127.0.0.1:{port}"


def probe_scheme(host: str, port: int, timeout: float = PROBE_TIMEOUT) -> Optional[str]:
    """`"http"` or `"https"` for what `host:port` serves, or None when it stayed silent.

    A plain HTTP server always answers a plaintext `HEAD`; a TLS listener drops it, so the
    probe never leaves a request half-sent to a server that is still waiting for a header.
    """
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except ConnectionRefusedError:
        raise
    except OSError:
        return None
    with sock:
        try:
            sock.sendall(_PROBE)
            head = b""
            while len(head) < 5:
                chunk = sock.recv(5 - len(head))
                if not chunk:
                    break
                head += chunk
        except (ConnectionResetError, ConnectionAbortedError):
            return "https"
        except OSError:
            return None
    return "http" if head == b"HTTP/" else "https"


def resolve_scheme(base_url: str) -> str:
    """`base_url` with the scheme its port serves; unchanged when the port stays silent."""
    parts = urllib.parse.urlsplit(base_url)
    scheme = probe_scheme(parts.hostname or "", parts.port or 80)
    return parts._replace(scheme=scheme).geturl() if scheme else base_url


def _error_detail(exc: urllib.error.HTTPError) -> Optional[Dict[str, Any]]:
    """The launcher's `{"reason", "message"}` detail, or None for any other body
    (e.g. FastAPI's bare `{"detail": "Not Found"}` from a launcher with no such route)."""
    try:
        detail = json.loads(exc.read().decode("utf-8")).get("detail")
    except (ValueError, AttributeError, OSError):
        return None
    finally:
        exc.close()
    if isinstance(detail, dict) and isinstance(detail.get("reason"), str):
        return detail
    return None


def job_identity(env: Mapping[str, str]) -> Optional[Tuple[str, str]]:
    """`(job id, run id)` of the scheduled Job run this process is, or None outside one."""
    job_id = (env.get(JOB_ID_ENV_VAR) or "").strip()
    run_id = (env.get(JOB_RUN_ID_ENV_VAR) or "").strip()
    return (job_id, run_id) if job_id and run_id else None


def classify_error(status: int, detail: Optional[Dict[str, Any]], via_job: bool = False) -> Tuple[int, str]:
    """`(exit code, result line)` for an HTTP error status plus its parsed detail."""
    if detail is None:
        if status == 404:
            what = "job outbox" if via_job else "outbox"
            return EXIT_UNAVAILABLE, f"UNAVAILABLE=endpoint-missing (the launcher has no {what} route; update it)"
        return EXIT_UNAVAILABLE, f"UNAVAILABLE=unexpected-http-{status}"
    reason = detail["reason"]
    message = str(detail.get("message") or "").strip()
    if reason == SESSION_HOST_UNREACHABLE:
        return EXIT_UNAVAILABLE, f"UNAVAILABLE={reason} ({message or 'session-host not answering'})"
    return EXIT_REFUSED, f"REFUSED={reason}" + (f": {message}" if message else "")


def classify_success(reply: Any) -> Tuple[int, str]:
    """A 2xx counts as sent only when it carries the stored entry's id."""
    reply = reply if isinstance(reply, dict) else {}
    entry = reply.get("entry")
    entry_id = entry.get("id") if isinstance(entry, dict) else None
    if reply.get("ok") is True and isinstance(entry_id, str) and entry_id:
        return EXIT_SENT, f"SENT={entry_id}"
    return EXIT_UNAVAILABLE, "UNAVAILABLE=unexpected-reply (the launcher answered without a stored entry)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect, so the launcher cannot hand this request on to another host."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _url_host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def _post(url: str, body: Dict[str, Any], timeout: float) -> Any:
    if _url_host(url) not in LOOPBACK_HOSTS:
        raise ValueError(f"refusing a non-loopback launcher host {_url_host(url)!r}")
    request = urllib.request.Request(  # noqa: S310 -- host checked as loopback above
        url, data=json.dumps(body).encode("utf-8"), method="POST", headers={"Content-Type": "application/json"},
    )
    context = None
    if url.startswith("https://"):
        context = ssl.create_default_context()
        context.check_hostname = False
        # security-exempt: loopback only (checked above, redirects refused); the launcher's certificate names the tailnet host
        context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=context))
    # The host is checked as loopback above and redirects are refused, so this reaches only the launcher on this PC.
    with opener.open(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_timeout(exc: BaseException) -> bool:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return isinstance(reason, TimeoutError)


def send(
    path: str,
    caption: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    base_url: Optional[str] = None,
    timeout: float = SEND_TIMEOUT,
) -> Tuple[int, str]:
    """POST `path` to the caller's session outbox, or its Job run's outbox when it has no session.

    Returns `(exit code, result line)`.
    """
    source = os.environ if env is None else env
    sid = (source.get(SESSION_ID_ENV_VAR) or "").strip()
    job = None if sid else job_identity(source)
    if sid:
        route = f"/api/claude-code/sessions/{urllib.parse.quote(sid, safe='')}/outbox"
    elif job:
        route = "/api/jobs/{}/runs/{}/outbox".format(*(urllib.parse.quote(part, safe="") for part in job))
    else:
        return EXIT_UNAVAILABLE, (
            f"UNAVAILABLE=no-launcher-session (neither {SESSION_ID_ENV_VAR} nor a Job run identity is set)"
        )
    base = base_url or launcher_base_url(source)
    host = _url_host(base)
    if host not in LOOPBACK_HOSTS:
        return EXIT_UNAVAILABLE, f"UNAVAILABLE=bad-base-url (refusing a non-loopback launcher host {host!r})"
    body: Dict[str, Any] = {"path": os.path.abspath(path)}
    if caption:
        body["caption"] = caption
    try:
        reply = _post(resolve_scheme(base).rstrip("/") + route, body, timeout)
    except urllib.error.HTTPError as exc:
        return classify_error(exc.code, _error_detail(exc), via_job=job is not None)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        if _is_timeout(exc):
            return EXIT_UNAVAILABLE, f"UNAVAILABLE=no-reply-within-{timeout:.0f}s (the file may or may not have been sent)"
        if isinstance(exc, (urllib.error.URLError, ConnectionRefusedError)):
            return EXIT_UNAVAILABLE, f"UNAVAILABLE=launcher-unreachable ({getattr(exc, 'reason', exc)})"
        return EXIT_UNAVAILABLE, f"UNAVAILABLE=connection-dropped ({type(exc).__name__}; the file may or may not have been sent)"
    except ValueError:
        return EXIT_UNAVAILABLE, "UNAVAILABLE=unexpected-reply (the launcher's answer was not JSON)"
    return classify_success(reply)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Send a file to the owner's chat view (app-launcher-lite outbox).")
    parser.add_argument("path", help="file to send (relative paths resolve against the current directory)")
    parser.add_argument("--caption", default=None, help="short caption shown with the file")
    parser.add_argument("--base-url", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    code, line = send(args.path, args.caption, base_url=args.base_url)
    sys.stdout.write(line + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
