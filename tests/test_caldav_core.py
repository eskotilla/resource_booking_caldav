# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestCalDAVCore(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env["resource.calendar"].create(
            {
                "name": "CalDAV test calendar",
                "attendance_ids": [
                    (0, 0, {"dayofweek": "0", "hour_from": 8.0, "hour_to": 17.0}),
                ],
            }
        )
        cls.booking_type = cls.env["resource.booking.type"].create(
            {
                "name": "CalDAV test type",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.manager = new_test_user(
            cls.env,
            login="caldav_manager",
            groups="base.group_user,resource_booking.group_manager",
        )
        cls.booking_user = new_test_user(
            cls.env,
            login="caldav_user",
            groups=(
                "base.group_user,base.group_user_regular,resource_booking.group_user"
            ),
        )

    def test_apikey_wizard_scope_includes_caldav(self):
        """The API key wizard must offer the 'caldav' scope besides 'rpc'."""
        scope_field = self.env["res.users.apikeys.description"]._fields["scope"]
        selection = scope_field._selection
        self.assertEqual(selection.get("rpc"), "RPC")
        self.assertEqual(selection.get("caldav"), "CalDAV")

    def test_api_key_caldav_scope(self):
        """Keys generated with the caldav scope authenticate and stay isolated."""
        apikeys = self.env["res.users.apikeys"]
        key = apikeys.with_user(self.booking_user)._generate(
            scope="caldav",
            name="CalDAV core test",
            expiration_date=fields.Datetime.now() + timedelta(days=30),
        )
        self.assertTrue(key)
        uid = apikeys._check_credentials(scope="caldav", key=key)
        self.assertEqual(uid, self.booking_user.id)
        # Exact scope matching: the same key must not authenticate elsewhere
        self.assertIsNone(apikeys._check_credentials(scope="rpc", key=key))
        self.assertIsNone(apikeys._check_credentials(scope="caldav", key="invalid"))

    def test_booking_type_caldav_published(self):
        """Managers configure the shared calendar; regular users only read."""
        self.assertFalse(self.booking_type.caldav_published)
        self.booking_type.with_user(self.manager).write({"caldav_published": True})
        self.assertTrue(self.booking_type.caldav_published)
        values = self.booking_type.with_user(self.booking_user).read(
            ["caldav_published"]
        )
        self.assertTrue(values[0]["caldav_published"])
        with self.assertRaises(AccessError):
            self.booking_type.with_user(self.booking_user).write(
                {"caldav_published": False}
            )

    def test_settings_sync_toggle(self):
        """The settings toggle stores its value in an ir.config_parameter."""
        icp = self.env["ir.config_parameter"].sudo()
        # Databases already configured for CalDAV have the parameter set.
        icp.search([("key", "=", "resource_booking_caldav.sync_enabled")]).unlink()
        self.assertFalse(icp.get_bool("resource_booking_caldav.sync_enabled"))
        settings = self.env["res.config.settings"].create(
            {"caldav_sync_enabled": True}
        )
        settings.set_values()
        self.assertTrue(icp.get_bool("resource_booking_caldav.sync_enabled"))
        # The toggle is read back from the config parameter
        values = self.env["res.config.settings"].default_get(["caldav_sync_enabled"])
        self.assertTrue(values["caldav_sync_enabled"])
