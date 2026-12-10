# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.resource_booking.tests.common import create_test_data

from ..models import caldav_sync


@tagged("post_install", "-at_install")
class CalDAVSyncTest(TransactionCase):
    """Base test class: bookings, CalDAV configuration, mocked client.

    ``create_test_data`` provides the booking type ``rbt``, other types, a
    partner and ``users``. The CalDAV server is never reached: CaldavClient is
    replaced by a mock whose responses each test configures.

    A calendar home is published for the users holding a valid *CalDAV* API
    key, so every key is revoked on setup and each test grants what it needs
    with :meth:`_grant_caldav_key` or :meth:`_grant_caldav_access`.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(
                cls.env.context,
                tracking_disable=True,
                no_reset_password=True,
                tz="UTC",
            )
        )
        create_test_data(cls)
        # Monday 2021-03-01 09:00 is within the Mon/MonTue availability.
        cls.monday_9am = "2021-03-01 09:00:00"

    def setUp(self):
        super().setUp()
        self.sync = self.env["resource.booking.caldav.sync"]
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_bool(f"{caldav_sync.ICP_PREFIX}sync_enabled", True)
        icp.set_str(f"{caldav_sync.ICP_PREFIX}server_url", "http://caldav.local")
        icp.set_str(f"{caldav_sync.ICP_PREFIX}service_password", "s3cret")
        # Calendar homes live at the root of the server, which is what lets
        # clients discover them: a database configured with a root collection
        # must not change the paths under test.
        icp.set_str(f"{caldav_sync.ICP_PREFIX}base_path", "")
        # The URL is derived from the public base URL when set: start from a
        # known state so tests do not depend on the database configuration.
        icp.search(
            [("key", "=", f"{caldav_sync.ICP_PREFIX}public_base_url")]
        ).unlink()
        # Which users get a calendar home depends on the API keys they hold,
        # so a database configured for CalDAV would change every sync.
        self._revoke_caldav_keys()
        # A database that already uses CalDAV brings its own published booking
        # types and registered calendars: tests need a deterministic set.
        self.env["resource.booking.type"].search([]).filtered(
            "caldav_published"
        ).caldav_published = False
        self.env["resource.booking.caldav.calendar"].search([]).unlink()
        # Bookings of other users would add personal calendars to the sync.
        self.env["resource.booking"].search(
            [("state", "!=", "canceled")]
        ).action_cancel()

    def _revoke_caldav_keys(self):
        """Remove every CalDAV key of the database."""
        self.env["res.users.apikeys"].sudo().search(
            [("scope", "=", "caldav")]
        ).unlink()

    def _grant_caldav_key(self, user):
        """Give a user the API key that opens their calendar home."""
        return (
            self.env["res.users.apikeys"]
            .with_user(user)
            ._generate(
                scope="caldav",
                name="test device",
                expiration_date=fields.Datetime.now() + timedelta(days=1),
            )
        )

    def _grant_caldav_access(self, user):
        """Give a user both the booking access and the CalDAV key."""
        groups = self.env.ref("base.group_user") | self.env.ref(
            "resource_booking.group_user"
        )
        user.group_ids |= groups
        return self._grant_caldav_key(user)

    def _make_booking(self, **values):
        vals = {
            "partner_ids": [(4, self.partner.id)],
            "start": self.monday_9am,
            "type_id": self.rbt.id,
            "user_id": self.users[0].id,
        }
        vals.update(values)
        return self.env["resource.booking"].create(vals)

    def _home(self, user):
        """Path of the calendar home of a user on the mocked server."""
        return f"/{user.login}"

    def _personal(self, user):
        return f"{self._home(user)}/{caldav_sync.PERSONAL_LEAF}"

    def _shared(self, user, booking_type):
        return f"{self._home(user)}/{caldav_sync.SHARED_LEAF}{booking_type.id}"

    def _mock_client(self, server_items=None, children=None):
        """Replace the CalDAV client by a mock.

        ``children`` is either a list (the same answer for every PROPFIND) or
        a ``{path: [child paths]}`` mapping, which is what the orphan cleanup
        needs to walk the calendar homes.
        """
        patcher = mock.patch.object(caldav_sync, "CaldavClient")
        client_class = patcher.start()
        self.addCleanup(patcher.stop)
        client = client_class.return_value
        client.ensure_calendar.return_value = True
        client.query_events.return_value = server_items or {}
        if isinstance(children, dict):
            client.list_collections.side_effect = lambda path: children.get(
                path.rstrip("/") or "/", []
            )
        else:
            client.list_collections.return_value = children or []
        return client
