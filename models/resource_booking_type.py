# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class ResourceBookingType(models.Model):
    _inherit = "resource.booking.type"

    caldav_published = fields.Boolean(
        string="Publish via CalDAV",
        help="Publish a read-only shared calendar for this booking type on "
        "the CalDAV server. Bookings of this type will appear in that "
        "calendar. Requires the CalDAV sync to be enabled in Settings.",
    )
