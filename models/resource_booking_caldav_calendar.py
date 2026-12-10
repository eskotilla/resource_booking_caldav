# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .caldav_client import CaldavError


class ResourceBookingCalDAVCalendar(models.Model):
    """One CalDAV calendar published by Odoo.

    Records are maintained by the synchronization engine: they mirror the
    calendars Odoo publishes, where they are found, and how many bookings
    each one holds. CalDAV clients only list the calendars of the calendar
    home of the authenticated user, so Odoo publishes a home per user
    holding their personal calendar plus one copy of every published
    booking type they may see: one booking type with three readers appears
    three times here, and each line carries the subscription URL of one
    user. They are read-only for users, who use them to know which
    calendars exist and to get their own subscription URL.
    """

    _name = "resource.booking.caldav.calendar"
    _description = "Resource Booking CalDAV Calendar"
    _order = "calendar_type, user_id, name, id"

    name = fields.Char(
        string="Calendar Name",
        required=True,
        readonly=True,
        help="Display name published to the CalDAV server.",
    )
    path = fields.Char(
        required=True,
        readonly=True,
        index=True,
        help="Path of the collection on the CalDAV server: the calendar "
        "home of a user (their login) plus the calendar inside it, e.g. "
        "/jdoe/personal or /jdoe/shared-12.",
    )
    url = fields.Char(
        string="Subscription URL",
        compute="_compute_url",
        help="URL to subscribe to this calendar, built from the configured "
        "public base URL of the CalDAV service. Each user subscribes with "
        "the URL of the calendar in their own calendar home: clients cannot "
        "read the home of somebody else.",
    )
    calendar_type = fields.Selection(
        selection=[
            ("shared", "Shared calendar"),
            ("personal", "Personal calendar"),
        ],
        string="Kind",
        required=True,
        readonly=True,
        default="shared",
        help="Shared calendars publish one booking type and are copied into "
        "the calendar home of every user allowed to see that type. Personal "
        "calendars publish the bookings organized by their owner.",
    )
    booking_type_id = fields.Many2one(
        comodel_name="resource.booking.type",
        string="Booking Type",
        readonly=True,
        index=True,
        ondelete="cascade",
        help="Booking type published as this shared calendar.",
    )
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="Calendar Home",
        required=True,
        readonly=True,
        index=True,
        ondelete="cascade",
        help="User whose calendar home holds this calendar. Its bookings "
        "are published in their own personal calendar; shared calendars are "
        "copied into the home of every user allowed to see the booking type.",
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        readonly=True,
        index=True,
        ondelete="set null",
        help="Company of the booking type. Personal calendars have none: "
        "they only hold bookings of one user.",
    )
    event_count = fields.Integer(
        string="Bookings Published",
        readonly=True,
        help="Number of bookings published as events by the last sync.",
    )
    last_sync = fields.Datetime(
        string="Last Synchronization",
        readonly=True,
    )
    sync_error = fields.Char(
        string="Last Error",
        readonly=True,
        help="What the CalDAV server answered the last time this calendar was "
        "written to. Cleared once it synchronizes again.",
    )
    active = fields.Boolean(default=True)
    can_sync = fields.Boolean(
        string="Synchronization Ready",
        compute="_compute_can_sync",
    )

    _path_uniq = models.Constraint(
        "UNIQUE (path)",
        "A CalDAV calendar is already registered for this path.",
    )
    _booking_type_uniq = models.Constraint(
        "UNIQUE (booking_type_id, user_id)",
        "A booking type publishes only one calendar per calendar home.",
    )

    @api.depends("path")
    def _compute_url(self):
        icp = self.env["ir.config_parameter"].sudo()
        base = icp.get_str("resource_booking_caldav.public_base_url")
        base = base or icp.get_str("resource_booking_caldav.server_url")
        base = (base or "").rstrip("/")
        for calendar in self:
            calendar.url = (
                f"{base}{calendar.path}/" if base and calendar.path else False
            )

    @api.depends_context("uid")
    def _compute_can_sync(self):
        config = self.env["resource.booking.caldav.sync"].sudo()._caldav_get_config()
        ready = self.env["resource.booking.caldav.sync"].sudo()._caldav_is_configured(
            config
        )
        for calendar in self:
            calendar.can_sync = ready

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_sync_now(self):
        """Publish the current state of bookings to the CalDAV server."""
        if not self.env.user.has_group("resource_booking.group_manager"):
            raise AccessError(
                _("Only resource booking managers can synchronize calendars.")
            )
        self.env["resource.booking.caldav.sync"].sudo()._caldav_cron_sync()
        return self._caldav_notification("success", _("Calendars synchronized."))

    def action_verify(self):
        """Compare the registered state with the calendars on the server."""
        self.ensure_one()
        sync = self.env["resource.booking.caldav.sync"].sudo()
        config = sync._caldav_get_config()
        if not sync._caldav_is_configured(config):
            raise UserError(
                _("CalDAV synchronization is not enabled and configured yet.")
            )
        try:
            events = sync._caldav_client(config).query_events(self.path)
        except CaldavError as error:
            raise UserError(
                _(
                    "The CalDAV server did not return %(path)s: %(error)s",
                    path=self.path,
                    error=error,
                )
            ) from error
        on_server = len(events)
        # Written as superuser: this only reports the state of the server.
        if on_server == self.event_count:
            self.sudo().sync_error = False
            return self._caldav_notification(
                "success",
                _(
                    "%(name)s holds %(count)s event(s) on the server.",
                    name=self.name,
                    count=on_server,
                ),
            )
        message = _(
            "The server holds %(server)s event(s), but Odoo published "
            "%(odoo)s. Synchronize to fix it.",
            server=on_server,
            odoo=self.event_count,
        )
        self.sudo().sync_error = message
        return self._caldav_notification("warning", message)

    def action_open_url(self):
        """Open the subscription URL in a new tab."""
        self.ensure_one()
        if not self.url:
            raise UserError(_("No URL is available for this calendar yet."))
        return {"type": "ir.actions.act_url", "url": self.url, "target": "new"}

    def _caldav_notification(self, notification_type, message):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": notification_type,
                "message": message,
                # Fetch the state written by the server again.
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }
