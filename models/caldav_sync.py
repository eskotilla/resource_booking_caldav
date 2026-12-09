# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib
import logging
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from odoo import _, fields, models
from odoo.exceptions import UserError

from .caldav_client import CaldavClient, CaldavError

_logger = logging.getLogger(__name__)

ICP_PREFIX = "resource_booking_caldav."

_VEVENT_RE = re.compile(r"BEGIN:VEVENT\r?\n(.*?)\r?\nEND:VEVENT", re.DOTALL)
_VOLATILE_PROPS = ("UID", "DTSTAMP")


def _ics_escape(text):
    """Escape a TEXT value per RFC 5545."""
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _ics_fold(line):
    """Fold a content line at 75 octets per RFC 5545 (CRLF + space)."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    chunks = []
    current = b""
    limit = 75
    for char in line:
        char_bytes = char.encode("utf-8")
        # Continuation lines start with a space, which counts as a byte.
        available = limit if not chunks else limit - 1
        if len(current) + len(char_bytes) > available:
            chunks.append(current)
            current = char_bytes
            limit = 75
        current += char_bytes
    if current:
        chunks.append(current)
    return "\r\n ".join(chunk.decode("utf-8") for chunk in chunks)


class ResourceBookingCalDAVSync(models.AbstractModel):
    _name = "resource.booking.caldav.sync"
    _description = "Resource Booking CalDAV Synchronization"

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def _caldav_get_config(self):
        """Read the CalDAV engine configuration from system parameters."""
        icp = self.env["ir.config_parameter"].sudo()
        base_path = icp.get_str(f"{ICP_PREFIX}base_path") or "/odoo-service"
        base_path = "/" + base_path.strip("/")
        return {
            "enabled": icp.get_bool(f"{ICP_PREFIX}sync_enabled"),
            "server_url": icp.get_str(f"{ICP_PREFIX}server_url"),
            "login": icp.get_str(f"{ICP_PREFIX}service_login") or "odoo-service",
            "password": icp.get_str(f"{ICP_PREFIX}service_password"),
            "base_path": base_path,
        }

    def _caldav_is_configured(self, config):
        return bool(config["enabled"] and config["server_url"] and config["password"])

    def _caldav_client(self, config):
        return CaldavClient(config["server_url"], config["login"], config["password"])

    def _caldav_shared_path(self, config, booking_type):
        return f"{config['base_path']}/shared/{booking_type.id}"

    def _caldav_personal_path(self, config, login):
        return f"{config['base_path']}/users/{login}"

    # ------------------------------------------------------------------
    # Desired state
    # ------------------------------------------------------------------

    def _caldav_bookings_domain(self):
        """Bookings worth publishing to a CalDAV calendar."""
        return [
            ("active", "=", True),
            ("state", "!=", "canceled"),
            ("start", "!=", False),
            ("stop", "!=", False),
        ]

    def _caldav_targets(self, config):
        """Compute (path, display_name, bookings, origin) tuples to publish.

        ``origin`` describes what the calendar comes from, so the published
        state can be registered on ``resource.booking.caldav.calendar``.
        """
        BookingType = self.env["resource.booking.type"].sudo()
        Booking = self.env["resource.booking"].sudo()
        targets = []
        # Shared calendars of published booking types.
        published_types = BookingType.search(
            [("caldav_published", "=", True), ("active", "=", True)]
        )
        for booking_type in published_types:
            bookings = Booking.search(
                [("type_id", "=", booking_type.id)] + self._caldav_bookings_domain()
            )
            targets.append(
                (
                    self._caldav_shared_path(config, booking_type),
                    booking_type.name,
                    bookings,
                    {
                        "calendar_type": "shared",
                        "booking_type_id": booking_type.id,
                        "company_id": booking_type.company_id.id,
                    },
                )
            )
        # Personal calendars of organizers of relevant bookings.
        own_bookings = Booking.search(self._caldav_bookings_domain())
        for user in own_bookings.mapped("user_id").filtered(lambda u: u.active):
            user_bookings = own_bookings.filtered(
                lambda b, user=user: b.user_id == user
            )
            targets.append(
                (
                    self._caldav_personal_path(config, user.login),
                    _("%(user)s (bookings)", user=user.name),
                    user_bookings,
                    {
                        "calendar_type": "personal",
                        "user_id": user.id,
                    },
                )
            )
        return targets

    # ------------------------------------------------------------------
    # iCalendar generation
    # ------------------------------------------------------------------

    def _caldav_uid_domain(self, config):
        from urllib.parse import urlsplit

        return urlsplit(config["server_url"]).hostname or "odoo"

    def _caldav_booking_uid(self, booking, config):
        return f"resource-booking-{booking.id}@{self._caldav_uid_domain(config)}"

    def _caldav_utc_datetime(self, booking, value):
        """Convert a booking datetime (naive, env tz) to a UTC iCal stamp."""
        aware = fields.Datetime.context_timestamp(booking, value)
        utc = aware.astimezone(ZoneInfo("UTC"))
        return utc.strftime("%Y%m%dT%H%M%SZ")

    def _caldav_booking_summary(self, booking):
        if booking.name:
            return booking.name
        partner = booking.partner_ids[:1]
        return _(
            "%(type)s - %(partner)s",
            type=booking.type_id.name,
            partner=partner.name or _("Attendees"),
        )

    def _caldav_ics_for_booking(self, booking, config):
        """Generate the full VCALENDAR document of one booking."""
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Altha Studio//Resource Booking CalDAV//EN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            "BEGIN:VEVENT",
            f"UID:{self._caldav_booking_uid(booking, config)}",
            f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART:{self._caldav_utc_datetime(booking, booking.start)}",
            f"DTEND:{self._caldav_utc_datetime(booking, booking.stop)}",
            f"SUMMARY:{_ics_escape(self._caldav_booking_summary(booking))}",
            "STATUS:" + ("CONFIRMED" if booking.state == "confirmed" else "TENTATIVE"),
            "TRANSP:OPAQUE",
        ]
        if booking.location:
            lines.append(f"LOCATION:{_ics_escape(booking.location)}")
        description = _("Resource booking %(name)s.", name=booking.display_name)
        if booking.type_id.requester_advice:
            description += "\n" + booking.type_id.requester_advice
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")
        lines += ["END:VEVENT", "END:VCALENDAR"]
        return "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"

    def _caldav_fingerprint(self, vcalendar):
        """Stable hash of a VEVENT, ignoring volatile properties.

        Radicale re-serializes stored items (it normalizes line endings,
        reorders properties and may fold lines differently), so the
        fingerprint must be robust against those transformations: it
        unfolds content lines, normalizes line endings, drops volatile
        properties (UID, DTSTAMP) and hashes the remaining properties as
        an order-independent set.
        """
        match = _VEVENT_RE.search(vcalendar or "")
        body = match.group(1) if match else vcalendar or ""
        body = body.replace("\r\n", "\n").replace("\r", "\n")
        # Unfold content lines (RFC 5545 3.1: a continuation line starts
        # with a single space or tab).
        lines = []
        for line in body.split("\n"):
            if line[:1] in (" ", "\t") and lines:
                lines[-1] += line[1:]
            else:
                lines.append(line)
        props = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            name = stripped.split(":", 1)[0].split(";", 1)[0].strip().upper()
            if name in _VOLATILE_PROPS:
                continue
            props.append(stripped)
        props.sort()
        return hashlib.sha256("\n".join(props).encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Sync engine
    # ------------------------------------------------------------------

    def _caldav_sync_collection(self, client, config, path, display_name, bookings):
        """Reconcile one collection: create missing, replace changed, drop stale."""
        client.ensure_calendar(path, display_name)
        server_items = client.query_events(path)
        desired = {}
        for booking in bookings:
            ics = self._caldav_ics_for_booking(booking, config)
            uid = self._caldav_booking_uid(booking, config)
            desired[uid] = ics
        put_count = delete_count = 0
        for uid, ics in desired.items():
            server_content = server_items.get(uid)
            if server_content is None or self._caldav_fingerprint(
                server_content
            ) != self._caldav_fingerprint(ics):
                client.put_event(path, uid, ics)
                put_count += 1
        for uid in set(server_items) - set(desired):
            client.delete_event(path, uid)
            delete_count += 1
        return put_count, delete_count

    # ------------------------------------------------------------------
    # Registry of published calendars
    # ------------------------------------------------------------------

    def _caldav_registry(self):
        return self.env["resource.booking.caldav.calendar"].sudo()

    def _caldav_register_calendar(
        self, path, display_name, origin, event_count=None, client=None, error=None
    ):
        """Register what Odoo last published on one CalDAV calendar.

        Keeps the published calendars visible from Odoo: where each one is,
        which booking type or organizer it comes from, how many bookings it
        holds and when it was synced. When a ``client`` is given, a renamed
        booking type is propagated to the server, as Radicale keeps the label
        given when the collection was created.
        """
        Calendar = self._caldav_registry()
        # Archived rows are reused: a path can be published again.
        calendar = Calendar.with_context(active_test=False).search(
            [("path", "=", path)], limit=1
        )
        values = {
            "name": display_name,
            "calendar_type": origin["calendar_type"],
            "booking_type_id": origin.get("booking_type_id"),
            "user_id": origin.get("user_id"),
            "company_id": origin.get("company_id"),
            "last_sync": fields.Datetime.now(),
            "sync_error": str(error) if error else False,
            "active": True,
        }
        if event_count is not None:
            values["event_count"] = event_count
        if client is not None and calendar and calendar.name != display_name:
            client.set_displayname(path, display_name)
        if calendar:
            calendar.write(values)
        else:
            calendar = Calendar.create(dict(values, path=path))
        return calendar

    def _caldav_archive_calendars(self, paths):
        """Archive calendars whose collection was removed from the server."""
        paths = [path.rstrip("/") for path in paths]
        if not paths:
            return
        self._caldav_registry().search([("path", "in", paths)]).write(
            {"active": False}
        )

    def _caldav_clean_orphan_collections(self, client, config):
        """Delete collections that no longer have a publishing target."""
        deleted = []
        base_path = config["base_path"]
        published_ids = set(
            self.env["resource.booking.type"]
            .sudo()
            .search([("caldav_published", "=", True), ("active", "=", True)])
            .ids
        )
        shared_prefix = f"{base_path}/shared/"
        for child in client.list_collections(f"{base_path}/shared"):
            if not child.startswith(shared_prefix):
                continue  # unexpected entry: not ours to manage
            type_id = child.removeprefix(shared_prefix)
            if not type_id.isdigit() or int(type_id) not in published_ids:
                client.delete_collection(child)
                deleted.append(child)
        users_prefix = f"{base_path}/users/"
        for child in client.list_collections(f"{base_path}/users"):
            if not child.startswith(users_prefix):
                continue  # unexpected entry: not ours to manage
            login = child.removeprefix(users_prefix)
            user = (
                self.env["res.users"]
                .sudo()
                .with_context(active_test=False)
                .search([("login", "=", login)], limit=1)
            )
            relevant = (
                user
                and user.active
                and bool(
                    self.env["resource.booking"]
                    .sudo()
                    .search_count(
                        [("user_id", "=", user.id)] + self._caldav_bookings_domain()
                    )
                )
            )
            if not relevant:
                client.delete_collection(child)
                deleted.append(child)
        return deleted

    def _caldav_cron_sync(self):
        """Cron entry point: publish all targets and clean orphans."""
        config = self._caldav_get_config()
        if not self._caldav_is_configured(config):
            _logger.debug("CalDAV sync disabled or not configured; skipping.")
            return
        client = self._caldav_client(config)
        failures = 0
        # Ensure the collection hierarchy exists: Radicale refuses to create
        # a collection under a missing parent (HTTP 409) or under a tagged
        # one (HTTP 403), so folder-like parents are plain MKCOL collections.
        base_path = config["base_path"]
        try:
            for parent in (
                base_path,
                f"{base_path}/shared",
                f"{base_path}/users",
            ):
                client.ensure_collection(parent)
        except (CaldavError, OSError) as error:
            _logger.error("CalDAV hierarchy creation failed: %s", error)
            raise UserError(
                _(
                    "Cannot create the CalDAV collection hierarchy: %(error)s",
                    error=error,
                )
            ) from error
        for path, display_name, bookings, origin in self._caldav_targets(config):
            try:
                put_count, delete_count = self._caldav_sync_collection(
                    client, config, path, display_name, bookings
                )
                self._caldav_register_calendar(
                    path,
                    display_name,
                    origin,
                    event_count=len(bookings),
                    client=client,
                )
                _logger.info(
                    "CalDAV sync %s: %d event(s) published, %d removed.",
                    path,
                    put_count,
                    delete_count,
                )
            except (CaldavError, OSError) as error:
                failures += 1
                _logger.error("CalDAV sync failed for %s: %s", path, error)
                self._caldav_register_calendar(
                    path, display_name, origin, error=error
                )
        try:
            deleted = self._caldav_clean_orphan_collections(client, config)
        except (CaldavError, OSError) as error:
            failures += 1
            deleted = []
            _logger.error("CalDAV orphan cleanup failed: %s", error)
        if deleted:
            _logger.info("CalDAV orphan collections removed: %s", ", ".join(deleted))
            self._caldav_archive_calendars(deleted)
        self.env["ir.config_parameter"].sudo().set_str(
            f"{ICP_PREFIX}last_sync", fields.Datetime.to_string(fields.Datetime.now())
        )
        if failures:
            raise UserError(
                _(
                    "CalDAV synchronization failed for %(count)d collection(s). "
                    "Check the server logs.",
                    count=failures,
                )
            )
