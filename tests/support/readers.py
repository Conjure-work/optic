"""A signed-in reader for a test client, the way the page is one.

The scan, the marks, the catalyst scan and the weekly update's plain write want a signed-in account since 2026-12-02
(tests/test_signin_required.py). A test that is about what such a reader may do, or about the work those addresses
start, signs one in with this, on a test that has the `accounts` fixture."""
from __future__ import annotations

from app.auth import config

PASSWORD = "tungsten-carbide-9"


def sign_in_reader(client, email: str = "reader@example.com"):
    """Register `email` (which signs the client in) and send the page's CSRF value from now on. Returns the client."""
    client.cookies.clear()
    client.headers.pop("x-optic-csrf", None)
    r = client.post("/api/auth/register", json={"first_name": "A", "last_name": "B", "email": email,
                                                "password": PASSWORD, "confirm_password": PASSWORD})
    assert r.status_code in (200, 201), r.text
    client.headers["x-optic-csrf"] = client.cookies.get(config.CSRF_COOKIE) or ""
    return client
