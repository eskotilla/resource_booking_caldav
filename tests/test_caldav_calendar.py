# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from psycopg2 import IntegrityError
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
        # The user whose calendar home the tests look at.
        self.home_user = self.users[0]
        self._grant_caldav_access(self.home_user)

    def _shared_rows(self, booking_type=None):
        return self.Calendar.search(
            [
                ("booking_type_id", "=", (booking_type or self.rbt).id),
                ("user_id", "=", self.home_user.id),
            ]
        )

    def _publish_once(self):
        """Publish the test booking type and run one sync cycle."""
        self.rbt.caldav_published = True
        self._make_booking(user_id=self.home_user.id)
        self._mock_client()
        self.sync._caldav_cron_sync()

    def _new_calendar(self, **values):
        values.setdefault("name", "Room")
        values.setdefault("path", self._shared(self.home_user, self.rbt))
        values.setdefault("user_id", self.home_user.id)
        return self.Calendar.create(values)

    def test_sync_registers_shared_and_personal(self):
        self.rbt.caldav_published = True
        self._make_booking(user_id=self.home_user.id)
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        shared = self._shared_rows()
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared.path, self._shared(self.home_user, self.rbt))
        self.assertEqual(shared.name, self.rbt.name)
        self.assertEqual(shared.calendar_type, "shared")
        self.assertEqual(shared.event_count, 1)
        self.assertEqual(shared.user_id, self.home_user)
        self.assertTrue(shared.last_sync)
        self.assertFalse(shared.sync_error)
        personal = self.Calendar.search(
            [("calendar_type", "=", "personal"), ("user_id", "=", self.home_user.id)]
        )
        self.assertEqual(len(personal), 1)
        self.assertEqual(personal.path, self._personal(self.home_user))
        self.assertEqual(personal.event_count, 1)
        self.assertEqual(shared.company_id, self.rbt.company_id)
        self.assertFalse(personal.company_id)
        # Only the home was labeled: nothing had been renamed.
        labeled = [call.args for call in client.set_displayname.call_args_list]
        self.assertEqual(labeled, [(self._home(self.home_user), self.home_user.name)])

    def test_sync_copies_a_published_type_per_home(self):
        """One registered calendar per user reading a published type."""
        other = self.users[1]
        self._grant_caldav_access(other)
        self.rbt.caldav_published = True
        self._make_booking(user_id=self.home_user.id)
        self._mock_client()
        self.sync._caldav_cron_sync()
        rows = self.Calendar.search([("booking_type_id", "=", self.rbt.id)])
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            set(rows.mapped("path")),
            {
                self._shared(self.home_user, self.rbt),
                self._shared(other, self.rbt),
            },
        )
        # Both copies publish the very same bookings.
        self.assertEqual(set(rows.mapped("event_count")), {1})

    def test_sync_updates_registered_count(self):
        self._publish_once()
        shared = self._shared_rows()
        self._make_booking(user_id=self.home_user.id, start="2021-03-01 11:00:00")
        self._mock_client()
        self.sync._caldav_cron_sync()
        self.assertEqual(self._shared_rows(), shared)
        self.assertEqual(shared.event_count, 2)

    def test_rename_published_type_updates_server_label(self):
        self._publish_once()
        self.rbt.name = "Renamed room"
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        pushed = [call.args for call in client.set_displayname.call_args_list]
        self.assertIn((self._shared(self.home_user, self.rbt), "Renamed room"), pushed)
        self.assertEqual(self._shared_rows().name, "Renamed room")
        # A further sync has nothing to rename.
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        pushed = [call.args for call in client.set_displayname.call_args_list]
        self.assertNotIn(
            (self._shared(self.home_user, self.rbt), "Renamed room"), pushed
        )

    def test_removed_collection_archives_row_and_reuse_on_republish(self):
        self._publish_once()
        shared_path = self._shared(self.home_user, self.rbt)
        self.rbt.caldav_published = False
        home = self._home(self.home_user)
        self._mock_client(children={"/": [home], home: [shared_path]})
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
        self._make_booking(user_id=self.home_user.id)
        self._mock_client()
        self.sync._caldav_cron_sync()
        rows = self.Calendar.search([])
        self.assertEqual(rows.mapped("calendar_type"), ["personal"])
        self.assertEqual(rows.user_id, self.home_user)
        self.assertFalse(rows.booking_type_id)
        self.assertFalse(rows.company_id)

    def test_no_personal_calendar_without_bookings(self):
        """A home with nothing to publish holds no personal calendar."""
        self._mock_client()
        self.sync._caldav_cron_sync()
        self.assertFalse(self.Calendar.search([("user_id", "=", self.home_user.id)]))

    def test_sync_failure_is_registered_on_the_calendar(self):
        self.rbt.caldav_published = True
        self._make_booking(user_id=self.home_user.id)
        client = self._mock_client()
        client.put_event.side_effect = caldav_client.CaldavError(
            "PUT", f"/{self.home_user.login}/shared-1/x.ics", 500, "boom"
        )
        # The failure is reported once the cycle is over. Catching the error
        # by hand keeps the writes: assertRaises rolls them back.
        try:
            self.sync._caldav_cron_sync()
        except UserError:
            pass
        else:
            self.fail("A failed cycle must raise a UserError")
        shared = self._shared_rows()
        self.assertEqual(len(shared), 1)
        self.assertIn("boom", shared.sync_error or "")

    def test_url_uses_public_base_url(self):
        icp = self.env["ir.config_parameter"].sudo()
        row = self._new_calendar()
        leaf = self._shared(self.home_user, self.rbt).strip("/")
        self.assertEqual(row.url, f"http://caldav.local/{leaf}/")
        icp.set_str(f"{caldav_sync.ICP_PREFIX}public_base_url", "http://cal.local/cd")
        # The URL comes from a configuration parameter: read it again.
        row.invalidate_recordset(["url"])
        self.assertEqual(row.url, f"http://cal.local/cd/{leaf}/")
        icp.search([("key", "=", f"{caldav_sync.ICP_PREFIX}public_base_url")]).unlink()
        row.invalidate_recordset(["url"])
        self.assertEqual(row.url, f"http://caldav.local/{leaf}/")

    def test_url_points_to_the_home_of_its_owner(self):
        """Each user subscribes with the URL of their own copy."""
        other = self.users[1]
        self._grant_caldav_access(other)
        row = self._new_calendar()
        other_row = self._new_calendar(
            path=self._shared(other, self.rbt), user_id=other.id
        )
        self.assertNotEqual(row.url, other_row.url)
        self.assertIn(f"/{other.login}/", other_row.url)

    def test_verify_compares_with_the_server(self):
        row = self._new_calendar(event_count=1)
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
        row = self._new_calendar()
        self.env["ir.config_parameter"].sudo().set_bool(
            f"{caldav_sync.ICP_PREFIX}sync_enabled", False
        )
        with self.assertRaises(UserError):
            row.action_verify()

    def test_open_url(self):
        row = self._new_calendar()
        action = row.action_open_url()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(action["url"], row.url)

    def test_one_calendar_per_home_and_booking_type(self):
        """A booking type publishes one calendar per calendar home."""
        self._new_calendar()
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self._new_calendar()
            self.Calendar.flush_model()

    def test_calendar_needs_a_home(self):
        """A calendar without a calendar home cannot be registered."""
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self.Calendar.create({"name": "Orphan", "path": "/nobody/personal"})
            self.Calendar.flush_model()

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
        row = self._new_calendar()
        self.assertEqual(row.with_user(user).read(["name"])[0]["name"], "Room")
        with self.assertRaises(AccessError):
            self.Calendar.with_user(user).create({"name": "X", "path": "/x/personal"})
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

    def test_booking_type_lists_the_published_calendars(self):
        self._publish_once()
        self.assertEqual(self.rbt.caldav_calendar_ids, self._shared_rows())
        self.assertEqual(self.rbt.caldav_calendar_count, 1)
        action = self.rbt.action_open_caldav_calendars()
        self.assertEqual(action["domain"], [("booking_type_id", "=", self.rbt.id)])
        other = self.env["resource.booking.type"].create({"name": "Not published"})
        self.assertFalse(other.caldav_published)
        self.assertFalse(other.caldav_calendar_ids)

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
        shared = self._new_calendar(
            company_id=self.rbt.company_id.id,
        )
        personal = self._new_calendar(
            name="My calendar", path=self._personal(self.home_user)
        )
        self.assertEqual(
            personal.with_user(manager_b).read(["name"])[0]["name"], "My calendar"
        )
        with self.assertRaises(AccessError):
            shared.with_user(manager_b).read(["name"])
