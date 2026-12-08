# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import binascii

from odoo import http
from odoo.http import request

CALDAV_AUTH_REALM = "Radicale"
LOOPBACK_ADDRESSES = frozenset(("127.0.0.1", "::1"))


class ResourceBookingCalDAVAuthController(http.Controller):
    """Authentication endpoint for the CalDAV reverse proxy.

    A WebDAV-aware reverse proxy (nginx ``auth_request``) forwards the
    client credentials here for every CalDAV request. Valid credentials
    (an Odoo login plus a *CalDAV*-scope API key used as the password)
    answer 200 with an ``X-CalDAV-User`` header carrying the login; the
    proxy maps it to the ``X-Remote-User`` header consumed by Radicale's
    ``http_x_remote_user`` authentication backend. Invalid credentials
    answer 401 with a ``WWW-Authenticate`` challenge so calendar clients
    prompt for credentials again.

    The endpoint is internal plumbing: it only answers loopback requests,
    since only the local reverse proxy is expected to call it. The route
    accepts any HTTP method because the proxy's authorization subrequest
    inherits the method of the CalDAV request being authorized (PUT,
    PROPFIND, ...).
    """

    @http.route(
        "/caldav_auth",
        type="http",
        auth="public",
        csrf=False,
        save_session=False,
    )
    def caldav_auth(self, **kw):
        if request.httprequest.remote_addr not in LOOPBACK_ADDRESSES:
            return request.make_response("", status=403)
        login, api_key = self._parse_basic_credentials()
        user = self._authenticate(login, api_key)
        if not user:
            return request.make_response(
                "",
                headers={"WWW-Authenticate": f'Basic realm="{CALDAV_AUTH_REALM}"'},
                status=401,
            )
        return request.make_response(
            "", headers={"X-CalDAV-User": user.login}, status=200
        )

    def _parse_basic_credentials(self):
        """Return ``(login, api_key)`` from the Basic Authorization header."""
        header = request.httprequest.headers.get("Authorization") or ""
        if not header.startswith("Basic "):
            return None, None
        try:
            decoded = base64.b64decode(header[6:].strip(), validate=True)
            login, separator, api_key = decoded.decode("utf-8").partition(":")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return None, None
        if not separator or not login or not api_key:
            return None, None
        return login, api_key

    def _authenticate(self, login, api_key):
        """Validate the API key and return its owner, if the pair is valid.

        The key must have the ``caldav`` scope, belong to an active user
        and not be expired (all enforced by the key validation itself).
        The login supplied by the client must also match the key owner,
        so a stray or misconfigured client cannot ride on someone else's
        key under a different identity.
        """
        if not login or not api_key:
            return None
        user_id = (
            request.env["res.users.apikeys"]
            .sudo()
            ._check_credentials(scope="caldav", key=api_key)
        )
        if not user_id:
            return None
        user = request.env["res.users"].sudo().browse(user_id)
        if user.login.lower() != login.lower():
            return None
        return user
