"""Remote-control security contract: this repo's redirect, replay and ticket behaviour.

The repo's one outbound fetch is `skills/_lib/send_file.py`'s POST to the launcher on this PC; it
serves no HTTP route, so it has no webhook and no WebSocket. Run it with
`python -m pytest tests/api/security` from the repo root (the gate's unittest run reads this file
through the security ratchet but does not collect it). Contract: docs/ratchets/safety/security-ratchet.md
("Safe remote control"); the checks: fleet_ratchets.security_contract.
"""

from __future__ import annotations

import sys
import urllib.error
import urllib.request
from pathlib import Path

from fleet_ratchets.security_contract import assert_redirect_to_metadata_refused

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills" / "_lib"))

import send_file  # noqa: E402


def test_a_redirect_to_the_metadata_address_is_refused() -> None:
    # `_post` builds its opener on `_NoRedirect`; the contract's redirecting server answers GET only,
    # so the handler is driven with a GET. urllib raises a refused 3xx as an HTTPError.
    opener = urllib.request.build_opener(send_file._NoRedirect)
    assert_redirect_to_metadata_refused(lambda url: opener.open(url, timeout=5), refused=urllib.error.HTTPError)


# security-contract-exempt: replay: the repo receives no webhook; it serves no HTTP route, and src/webhook_replay.py is vendored with no caller here
# security-contract-exempt: ticket: the repo opens no WebSocket and mints no ticket; it serves no socket route
