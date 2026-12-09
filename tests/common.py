# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest import mock

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.resource_booking.tests.common import create_test_data

from ..models import caldav_sync


@tagged("post_install", "-at_install")
class CalDAVSyncTest(TransactionCase):
    """Base test class: bookings, CalDAV configuration, mocked client.

    ``create_test_data`` provides the booking type ``rbt``, other types, a
    partner and ``users``. The CalDAV server is never reached: CaldavClient is
    replaced by a mock whose responses each test configures.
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
        # The URL is derived from the public base URL when set: start from a
        # known state so tests do not depend on the database configuration.
        icp.search(
            [("key", "=", f"{caldav_sync.ICP_PREFIX}public_base_url")]
        ).unlink()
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

    def _make_booking(self, **values):
        vals = {
            "partner_ids": [(4, self.partner.id)],
            "start": self.monday_9am,
            "type_id": self.rbt.id,
            "user_id": self.users[0].id,
        }
        vals.update(values)
        return self.env["resource.booking"].create(vals)

    def _mock_client(self, server_items=None, children=None):
        patcher = mock.patch.object(caldav_sync, "CaldavClient")
        client_class = patcher.start()
        self.addCleanup(patcher.stop)
        client = client_class.return_value
        client.ensure_calendar.return_value = True
        client.query_events.return_value = server_items or {}
        client.list_collections.return_value = children or []
        return client
