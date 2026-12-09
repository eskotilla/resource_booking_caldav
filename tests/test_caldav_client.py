# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest import mock

from odoo.tests.common import TransactionCase

from ..models import caldav_client

ICS = (
    "BEGIN:VCALENDAR\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:client-test-1@example.com\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


class TestCaldavClientAuth(TransactionCase):
    """The client identifies itself through the ``X-Remote-User`` header
    (what Radicale's ``http_x_remote_user`` backend reads) and, when a
    password is configured, through Basic credentials as well so the same
    client also works through a validating reverse proxy."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(caldav_client, "requests")
        self.requests = patcher.start()
        self.addCleanup(patcher.stop)
        self.requests.request.return_value = mock.Mock(
            status_code=201, text="", content=b""
        )

    def _client(self, password="s3cret"):
        return caldav_client.CaldavClient(
            "http://127.0.0.1:5232", "odoo-service", password
        )

    def _call_kwargs(self):
        self.assertTrue(self.requests.request.called)
        return self.requests.request.call_args.kwargs

    def test_sends_remote_user_header_and_basic_credentials(self):
        self._client().put_event(
            "/odoo-service/shared/1", "client-test-1@example.com", ICS
        )
        kwargs = self._call_kwargs()
        self.assertEqual(kwargs["headers"]["X-Remote-User"], "odoo-service")
        self.assertEqual(kwargs["auth"], ("odoo-service", "s3cret"))

    def test_no_basic_credentials_without_password(self):
        self._client(password="").put_event(
            "/odoo-service/shared/1", "client-test-1@example.com", ICS
        )
        kwargs = self._call_kwargs()
        self.assertIsNone(kwargs["auth"])
        self.assertEqual(kwargs["headers"]["X-Remote-User"], "odoo-service")

    def test_existing_headers_are_preserved(self):
        self._client().ensure_collection("/odoo-service")
        kwargs = self._call_kwargs()
        self.assertEqual(
            kwargs["headers"]["Content-Type"], "application/xml; charset=utf-8"
        )
        self.assertEqual(kwargs["headers"]["X-Remote-User"], "odoo-service")

    def test_ensure_calendar_labels_new_collection(self):
        """Creating a calendar must PROPPATCH its display name.

        Regression test: the PROPPATCH call used to miss the display name
        argument, so freshly created collections reached the server
        unlabeled (and the sync crashed against a real Radicale).
        """

        def fake_request(method, url, **kwargs):
            status = 201 if method == "MKCALENDAR" else 207
            return mock.Mock(status_code=status, text="", content=b"")

        self.requests.request.side_effect = fake_request
        created = self._client().ensure_calendar("/odoo-service/shared/1", "My Room")
        self.assertTrue(created)
        proppatch = [
            call
            for call in self.requests.request.call_args_list
            if call.args[0] == "PROPPATCH"
        ]
        self.assertEqual(len(proppatch), 1)
        self.assertIn(b"My Room", proppatch[0].kwargs["data"])
