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
    caldav_calendar_ids = fields.Many2many(
        comodel_name="resource.booking.caldav.calendar",
        string="CalDAV Calendars",
        compute="_compute_caldav_calendar_ids",
        help="Calendars published on the CalDAV server for this booking "
        "type: one copy per calendar home, that is, per user allowed to see "
        "this booking type. They appear here once the bookings of this type "
        "are synchronized.",
    )
    caldav_calendar_count = fields.Integer(
        string="CalDAV Calendar Count",
        compute="_compute_caldav_calendar_ids",
    )

    @api.depends("caldav_published")
    def _compute_caldav_calendar_ids(self):
        calendars = self.env["resource.booking.caldav.calendar"].search(
            [("booking_type_id", "in", self.ids)]
        )
        for booking_type in self:
            booking_type.caldav_calendar_ids = calendars.filtered(
                lambda calendar: calendar.booking_type_id == booking_type
            )
            booking_type.caldav_calendar_count = len(booking_type.caldav_calendar_ids)

    def action_open_caldav_calendars(self):
        """Show the calendars published for this booking type."""
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "resource_booking_caldav.resource_booking_caldav_calendar_action"
        )
        action["domain"] = [("booking_type_id", "=", self.id)]
        action["context"] = {"search_default_group_type": 1}
        return action
