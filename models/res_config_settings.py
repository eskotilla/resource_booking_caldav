# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import _, api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    caldav_sync_enabled = fields.Boolean(
        string="CalDAV Sync",
        help="Synchronize resource booking calendars with a CalDAV server so "
        "smartphones and other calendar clients can read them. Odoo remains "
        "the source of truth: published calendars are read-only for external "
        "clients.",
        config_parameter="resource_booking_caldav.sync_enabled",
    )
    caldav_server_url = fields.Char(
        string="CalDAV Server URL",
        help="Base URL of the CalDAV service, including any path prefix, e.g. "
        "https://example.com/caldav or http://127.0.0.1:5232.",
        config_parameter="resource_booking_caldav.server_url",
    )
    caldav_service_login = fields.Char(
        string="Service User",
        default="odoo-service",
        help="Technical user owning the published collections. Its API key, "
        "with the CalDAV scope, is used to write on the CalDAV server.",
        config_parameter="resource_booking_caldav.service_login",
    )
    caldav_service_password = fields.Char(
        string="API Key",
        help="API key of the service user, with the CalDAV scope.",
        config_parameter="resource_booking_caldav.service_password",
    )
    caldav_base_path = fields.Char(
        string="Root Collection",
        help="Optional collection holding all published calendars, e.g. "
        "/company. Leave it empty: calendar clients discover the calendars "
        "of a user through the calendar home found at /<login>, and a root "
        "collection would move the homes one level down, where clients no "
        "longer find them. Only use it when every client subscribes to the "
        "calendars by URL.",
        config_parameter="resource_booking_caldav.base_path",
    )
    caldav_public_base_url = fields.Char(
        string="Public CalDAV URL",
        help="Base URL calendar clients use to reach the service, including "
        "the prefix added by the reverse proxy, e.g. "
        "https://cal.example.com/caldav. Subscription URLs shown on the "
        "CalDAV calendars are built from it; when empty, the server URL "
        "above is used instead.",
        config_parameter="resource_booking_caldav.public_base_url",
    )
    caldav_calendar_count = fields.Integer(
        string="Published Calendars",
        compute="_compute_caldav_status",
    )
    caldav_last_sync = fields.Datetime(
        string="Last Synchronization",
        compute="_compute_caldav_status",
    )

    @api.depends_context("uid")
    def _compute_caldav_status(self):
        icp = self.env["ir.config_parameter"].sudo()
        raw_last_sync = icp.get_str("resource_booking_caldav.last_sync")
        last_sync = False
        if raw_last_sync:
            last_sync = fields.Datetime.from_string(raw_last_sync)
        count = self.env["resource.booking.caldav.calendar"].sudo().search_count([])
        for setting in self:
            setting.caldav_last_sync = last_sync
            setting.caldav_calendar_count = count

    def action_open_caldav_calendars(self):
        """Jump to the calendars published by this instance."""
        return self.env["ir.actions.actions"]._for_xml_id(
            "resource_booking_caldav.resource_booking_caldav_calendar_action"
        )

    def action_sync_caldav_now(self):
        """Publish the current state of bookings without waiting for the cron."""
        self.env["resource.booking.caldav.sync"].sudo()._caldav_cron_sync()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("CalDAV"),
                "message": _(
                    "Calendars synchronized. Check the CalDAV Calendars menu "
                    "for the published calendars and their URLs."
                ),
            },
        }
