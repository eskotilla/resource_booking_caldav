# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.tests.common import HttpCase, tagged

from ..controllers import caldav_auth


@tagged("post_install", "-at_install")
class TestCalDAVAuthEndpoint(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env["res.users"].create(
            {
                "name": "CalDAV Auth Test",
                "login": "caldav.auth.test",
                "group_ids": [
                    (4, cls.env.ref("base.group_user").id),
                    (4, cls.env.ref("base.group_user_regular").id),
                ],
            }
        )
        cls.api_key = (
            cls.env["res.users.apikeys"]
            .with_user(cls.user)
            ._generate(
                scope="caldav",
                name="CalDAV auth test",
                expiration_date=fields.Datetime.now() + timedelta(days=30),
            )
        )

    def _auth_headers(self, login=None, key=None):
        if login is None:
            login = self.user.login
        if key is None:
            key = self.api_key
        token = base64.b64encode(f"{login}:{key}".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    def test_valid_credentials(self):
        response = self.url_open("/caldav_auth", headers=self._auth_headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-CalDAV-User"), self.user.login)

    def test_any_method_is_accepted(self):
        # The proxy's authorization subrequest inherits the method of the
        # CalDAV request being authorized.
        for method in ("GET", "PUT", "DELETE", "PROPFIND", "MKCALENDAR"):
            with self.subTest(method=method):
                response = self.url_open(
                    "/caldav_auth", method=method, headers=self._auth_headers()
                )
                self.assertEqual(response.status_code, 200)

    def test_invalid_key(self):
        response = self.url_open(
            "/caldav_auth", headers=self._auth_headers(key="not-a-valid-key")
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("Basic", response.headers.get("WWW-Authenticate", ""))

    def test_missing_credentials(self):
        response = self.url_open("/caldav_auth")
        self.assertEqual(response.status_code, 401)

    def test_malformed_authorization(self):
        for header in (
            "Basic !!!not-base64!!!",
            "Bearer whatever",
            "Basic " + base64.b64encode(b"nocolonhere").decode(),
        ):
            with self.subTest(header=header):
                response = self.url_open(
                    "/caldav_auth", headers={"Authorization": header}
                )
                self.assertEqual(response.status_code, 401)

    def test_login_mismatch(self):
        response = self.url_open(
            "/caldav_auth", headers=self._auth_headers(login="someone.else")
        )
        self.assertEqual(response.status_code, 401)

    def test_inactive_user(self):
        self.user.active = False
        response = self.url_open("/caldav_auth", headers=self._auth_headers())
        self.assertEqual(response.status_code, 401)

    def test_non_loopback_request_is_refused(self):
        with mock.patch.object(
            caldav_auth, "LOOPBACK_ADDRESSES", frozenset(("10.20.30.40",))
        ):
            response = self.url_open("/caldav_auth", headers=self._auth_headers())
        self.assertEqual(response.status_code, 403)
