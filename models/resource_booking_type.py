# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class ResourceBookingType(models.Model):
    _inherit = "resource.booking.type"

    caldav_published = fields.Boolean(
        string="Publish via CalDAV",
        help="Publish a read-only shared calendar for this booking type on "
        "the CalDAV server. Bookings of this type will appear in that "
        "calendar. Organizers see their bookings in their own personal "
        "calendar, whatever the type. Requires the CalDAV sync to be "
        "enabled in Settings.",
    )
    caldav_calendar_id = fields.Many2one(
        comodel_name="resource.booking.caldav.calendar",
        string="CalDAV Calendar",
        compute="_compute_caldav_calendar",
        help="Calendar published on the CalDAV server for this booking type. "
        "It appears here after the bookings of this type are synchronized.",
    )

    @api.depends("caldav_published")
    def _compute_caldav_calendar(self):
        calendars = self.env["resource.booking.caldav.calendar"].search(
            [("booking_type_id", "in", self.ids)]
        )
        by_type = {}
        for calendar in calendars:
            by_type.setdefault(calendar.booking_type_id.id, calendar)
        empty = calendars.browse()
        for booking_type in self:
            booking_type.caldav_calendar_id = by_type.get(
                booking_type.id, empty
            )
