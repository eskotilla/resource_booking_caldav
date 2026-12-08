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
