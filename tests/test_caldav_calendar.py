# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from ..models import caldav_client, caldav_sync
from .common import CalDAVSyncTest


@tagged("post_install", "-at_install")
class TestCalDAVCalendar(CalDAVSyncTest):
    """The registry of calendars published by the sync engine."""

    def setUp(self):
        super().setUp()
        self.Calendar = self.env["resource.booking.caldav.calendar"]

    def _shared_row(self, booking_type=None):
        return self.Calendar.search(
            [("booking_type_id", "=", (booking_type or self.rbt).id)]
        )

    def _publish_once(self):
        """Publish the test booking type and run one sync cycle."""
        self.rbt.caldav_published = True
        self._make_booking()
        self._mock_client()
        self.sync._caldav_cron_sync()

    def test_sync_registers_shared_and_personal(self):
        self.rbt.caldav_published = True
        self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        shared = self._shared_row()
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared.path, f"/odoo-service/shared/{self.rbt.id}")
        self.assertEqual(shared.name, self.rbt.name)
        self.assertEqual(shared.calendar_type, "shared")
        self.assertEqual(shared.event_count, 1)
        self.assertTrue(shared.last_sync)
        self.assertFalse(shared.sync_error)
        personal = self.Calendar.search([("user_id", "=", self.users[0].id)])
        self.assertEqual(len(personal), 1)
        self.assertEqual(personal.path, "/odoo-service/users/user_0")
        self.assertEqual(personal.calendar_type, "personal")
        self.assertEqual(personal.event_count, 1)
        self.assertEqual(shared.company_id, self.rbt.company_id)
        self.assertFalse(personal.company_id)
        # Nothing was renamed, so no label was pushed to the server.
        client.set_displayname.assert_not_called()

    def test_sync_updates_registered_count(self):
        self._publish_once()
        shared = self._shared_row()
        self._make_booking(start="2021-03-01 11:00:00")
        self._mock_client()
        self.sync._caldav_cron_sync()
        self.assertEqual(self._shared_row(), shared)
        self.assertEqual(shared.event_count, 2)

    def test_rename_published_type_updates_server_label(self):
        self._publish_once()
        self.rbt.name = "Renamed room"
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        pushed = [call.args for call in client.set_displayname.call_args_list]
        self.assertIn((f"/odoo-service/shared/{self.rbt.id}", "Renamed room"), pushed)
        self.assertEqual(self._shared_row().name, "Renamed room")
        # A further sync has nothing to rename.
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        client.set_displayname.assert_not_called()

    def test_removed_collection_archives_row_and_reuse_on_republish(self):
        self._publish_once()
        shared_path = f"/odoo-service/shared/{self.rbt.id}"
        self.rbt.caldav_published = False
        self._mock_client(children=[shared_path])
        self.sync._caldav_cron_sync()
        rows = self.Calendar.with_context(active_test=False).search(
            [("path", "=", shared_path)]
        )
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows.active)
        # Republishing reuses the archived row instead of duplicating it.
        self.rbt.caldav_published = True
        self._mock_client()
        self.sync._caldav_cron_sync()
        self.assertEqual(self.Calendar.browse(rows.id).active, True)
        self.assertEqual(
            self.Calendar.with_context(active_test=False).search_count(
                [("path", "=", shared_path)]
            ),
            1,
        )

    def test_personal_calendar_without_published_type(self):
        """Personal calendars do not depend on *Publish via CalDAV*."""
        self._make_booking()
        self._mock_client()
        self.sync._caldav_cron_sync()
        rows = self.Calendar.search([])
        self.assertEqual(rows.mapped("calendar_type"), ["personal"])
        self.assertEqual(rows.user_id, self.users[0])
        self.assertFalse(rows.booking_type_id)
        self.assertFalse(rows.company_id)

    def test_sync_failure_is_registered_on_the_calendar(self):
        self.rbt.caldav_published = True
        self._make_booking()
        client = self._mock_client()
        client.put_event.side_effect = caldav_client.CaldavError(
            "PUT", "/odoo-service/shared/1/x.ics", 500, "boom"
        )
        # The failure is reported once the cycle is over. Catching the error
        # by hand keeps the writes: assertRaises rolls them back.
        try:
            self.sync._caldav_cron_sync()
        except UserError:
            pass
        else:
            self.fail("A failed cycle must raise a UserError")
        shared = self._shared_row()
        self.assertEqual(len(shared), 1)
        self.assertIn("boom", shared.sync_error or "")

    def test_url_uses_public_base_url(self):
        icp = self.env["ir.config_parameter"].sudo()
        row = self.Calendar.create({"name": "Room", "path": "/odoo-service/shared/9"})
        self.assertEqual(row.url, "http://caldav.local/odoo-service/shared/9/")
        icp.set_str(f"{caldav_sync.ICP_PREFIX}public_base_url", "http://cal.local/cd")
        # The URL comes from a configuration parameter: read it again.
        row.invalidate_recordset(["url"])
        self.assertEqual(row.url, "http://cal.local/cd/odoo-service/shared/9/")
        icp.search([("key", "=", f"{caldav_sync.ICP_PREFIX}public_base_url")]).unlink()
        row.invalidate_recordset(["url"])
        self.assertEqual(row.url, "http://caldav.local/odoo-service/shared/9/")

    def test_verify_compares_with_the_server(self):
        row = self.Calendar.create(
            {"name": "Room", "path": "/odoo-service/shared/9", "event_count": 1}
        )
        two_events = {
            f"event-{index}@example.com": "BEGIN:VCALENDAR\r\nEND:VCALENDAR"
            for index in range(2)
        }
        self._mock_client(server_items=two_events)
        notification = row.action_verify()
        self.assertEqual(notification["params"]["type"], "warning")
        self.assertTrue(row.sync_error)
        self._mock_client(server_items={next(iter(two_events)): "BEGIN:VCALENDAR"})
        notification = row.action_verify()
        self.assertEqual(notification["params"]["type"], "success")
        self.assertFalse(row.sync_error)

    def test_verify_needs_configuration(self):
        row = self.Calendar.create({"name": "Room", "path": "/odoo-service/shared/9"})
        self.env["ir.config_parameter"].sudo().set_bool(
            f"{caldav_sync.ICP_PREFIX}sync_enabled", False
        )
        with self.assertRaises(UserError):
            row.action_verify()

    def test_open_url(self):
        row = self.Calendar.create({"name": "Room", "path": "/odoo-service/shared/9"})
        action = row.action_open_url()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(action["url"], row.url)

    def test_users_read_but_do_not_synchronize(self):
        user = self.env["res.users"].create(
            {
                "name": "Worker",
                "login": "worker@example.com",
                "group_ids": [
                    (4, self.ref("base.group_user")),
                    (4, self.ref("resource_booking.group_user")),
                ],
            }
        )
        row = self.Calendar.create({"name": "Room", "path": "/odoo-service/shared/9"})
        self.assertEqual(row.with_user(user).read(["name"])[0]["name"], "Room")
        with self.assertRaises(AccessError):
            self.Calendar.with_user(user).create({"name": "X", "path": "/x"})
        with self.assertRaises(AccessError):
            row.with_user(user).action_sync_now()

    def test_settings_report_status(self):
        self._publish_once()
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(
            settings.caldav_calendar_count, self.Calendar.search_count([])
        )
        self.assertGreaterEqual(settings.caldav_calendar_count, 1)
        self.assertTrue(settings.caldav_last_sync)
        action = settings.action_open_caldav_calendars()
        self.assertEqual(action["res_model"], "resource.booking.caldav.calendar")

    def test_booking_type_links_to_its_calendar(self):
        self._publish_once()
        self.assertEqual(self.rbt.caldav_calendar_id, self._shared_row())
        other = self.env["resource.booking.type"].create({"name": "Not published"})
        self.assertFalse(other.caldav_published)
        self.assertFalse(other.caldav_calendar_id)

    def test_company_managers_only_see_their_calendars(self):
        """Shared calendars follow the booking type's company."""
        company_b = self.env["res.company"].create({"name": "Company B"})
        manager_b = self.env["res.users"].create(
            {
                "name": "Manager B",
                "login": "manager.b",
                "company_id": company_b.id,
                "company_ids": [(6, 0, company_b.ids)],
                "group_ids": [
                    (4, self.ref("base.group_user")),
                    (4, self.ref("resource_booking.group_manager")),
                ],
            }
        )
        shared = self.Calendar.create(
            {
                "name": "Room",
                "path": "/odoo-service/shared/8",
                "company_id": self.rbt.company_id.id,
            }
        )
        personal = self.Calendar.create(
            {"name": "My calendar", "path": "/odoo-service/users/me"}
        )
        self.assertEqual(
            personal.with_user(manager_b).read(["name"])[0]["name"], "My calendar"
        )
        with self.assertRaises(AccessError):
            shared.with_user(manager_b).read(["name"])
