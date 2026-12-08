# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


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
        help="Technical user owning the calendars on the CalDAV server. Odoo "
        "publishes all collections as this user.",
        config_parameter="resource_booking_caldav.service_login",
    )
    caldav_service_password = fields.Char(
        string="Service Password",
        help="Password of the service user on the CalDAV server. Stored in "
        "system parameters; restrict access to your administrators.",
        config_parameter="resource_booking_caldav.service_password",
    )
    caldav_base_path = fields.Char(
        string="Calendars Base Path",
        default="/odoo-service",
        help="Path prefix of the calendars on the CalDAV server. Personal "
        "calendars live in <base>/users/<login> and shared calendars in "
        "<base>/shared/<booking type>.",
        config_parameter="resource_booking_caldav.base_path",
    )
