# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib
import logging
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

from .caldav_client import CaldavClient, CaldavError

_logger = logging.getLogger(__name__)

ICP_PREFIX = "resource_booking_caldav."

_VEVENT_RE = re.compile(r"BEGIN:VEVENT\r?\n(.*?)\r?\nEND:VEVENT", re.DOTALL)
_VOLATILE_PROPS = ("UID", "DTSTAMP")

# Leaf names of the collections maintained inside a calendar home.
PERSONAL_LEAF = "personal"
SHARED_LEAF = "shared-"
# Logins become collection paths, and Radicale stores them as directory
# names, so only boring logins are usable. Anything else is skipped.
SAFE_LOGIN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9@._+-]{0,63}")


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
        base_path = (icp.get_str(f"{ICP_PREFIX}base_path") or "").strip("/")
        return {
            "enabled": icp.get_bool(f"{ICP_PREFIX}sync_enabled"),
            "server_url": icp.get_str(f"{ICP_PREFIX}server_url"),
            "login": icp.get_str(f"{ICP_PREFIX}service_login") or "odoo-service",
            "password": icp.get_str(f"{ICP_PREFIX}service_password"),
            # Empty by default: see the module README for why a root
            # collection breaks client discovery.
            "base_path": f"/{base_path}" if base_path else "",
        }

    def _caldav_is_configured(self, config):
        return bool(config["enabled"] and config["server_url"] and config["password"])

    def _caldav_client(self, config):
        return CaldavClient(config["server_url"], config["login"], config["password"])

    # ------------------------------------------------------------------
    # Collection layout
    # ------------------------------------------------------------------
    #
    # CalDAV clients discover the calendars of a user by reading the
    # ``calendar-home-set`` of their principal, and Radicale only answers
    # that property for collections whose path has no slash at all
    # (``storage.BaseCollection.is_principal``). So the calendar home of a
    # user must be a first-level collection named after their login:
    #
    #   /<login>/                  home folder (untagged, the principal)
    #   /<login>/personal/         personal calendar of that user
    #   /<login>/shared-<type>/    copy of one published booking type
    #
    # Everything Odoo publishes therefore lives inside the home of the user
    # reading it, which is also what keeps read-only access simple: a user
    # can only ever read ``/<their login>/...``. A root collection would
    # hide the homes from clients (their depth would no longer be 1), which
    # is why ``base_path`` is empty by default.

    def _caldav_home_path(self, config, login):
        return f"{config['base_path']}/{login}"

    def _caldav_personal_path(self, config, login):
        return f"{self._caldav_home_path(config, login)}/{PERSONAL_LEAF}"

    def _caldav_shared_path(self, config, login, booking_type):
        return (
            f"{self._caldav_home_path(config, login)}"
            f"/{SHARED_LEAF}{booking_type.id}"
        )

    def _caldav_home_users(self, config):
        """Internal users that hold a calendar home on the CalDAV server.

        A home is published for the users holding a valid *CalDAV* API key:
        that key is precisely what lets a client authenticate, so publishing
        homes for other users would only add collections nobody can read.
        The service account is excluded (it writes on behalf of everybody
        and needs no home of its own).
        """
        keys = self.env["res.users.apikeys"].sudo().search(
            [
                ("scope", "=", "caldav"),
                "|",
                ("expiration_date", "=", False),
                ("expiration_date", ">", fields.Datetime.now()),
            ]
        )
        service_login = (config["login"] or "").casefold()
        users = self.env["res.users"]
        for user in keys.user_id:
            login = user.login or ""
            if user.share or not user.active or login.casefold() == service_login:
                continue
            if not SAFE_LOGIN_RE.fullmatch(login):
                _logger.warning(
                    "CalDAV: login %r cannot be used as a calendar home "
                    "path; skipping this user.",
                    login,
                )
                continue
            users |= user
        return users

    def _caldav_types_for_user(self, user, published_types):
        """Published booking types whose shared calendar this user gets.

        The access rights and record rules of ``resource.booking.type``
        decide: a user only receives a copy of the calendars they are
        allowed to open in Odoo, so users without access to the bookings app
        get their personal calendar only.
        """
        if not published_types:
            return published_types
        try:
            return published_types.with_user(user).search(
                [("id", "in", published_types.ids)]
            )
        except AccessError:
            _logger.debug(
                "CalDAV: %s has no access to booking types; publishing no "
                "shared calendars for them.",
                user.login,
            )
            return published_types.browse()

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

    def _caldav_targets(self, config, home_users=None):
        """Compute (path, display_name, bookings, origin) tuples to publish.

        Every calendar home gets its own copies: the personal calendar of its
        owner (only when they organize anything) plus one copy of each
        published booking type the owner may see. ``origin`` describes what
        each calendar comes from, so the published state can be registered on
        ``resource.booking.caldav.calendar``.
        """
        BookingType = self.env["resource.booking.type"].sudo()
        Booking = self.env["resource.booking"].sudo()
        if home_users is None:
            home_users = self._caldav_home_users(config)
        published_types = BookingType.search(
            [("caldav_published", "=", True), ("active", "=", True)]
        )
        # The bookings of a shared booking type are the same for everybody
        # allowed to see it: compute them once per type.
        bookings_by_type = {
            booking_type.id: Booking.search(
                [("type_id", "=", booking_type.id)] + self._caldav_bookings_domain()
            )
            for booking_type in published_types
        }
        empty_bookings = Booking.browse()
        bookings_by_user = {}
        for booking in Booking.search(self._caldav_bookings_domain()):
            bookings_by_user[booking.user_id.id] = (
                bookings_by_user.get(booking.user_id.id, empty_bookings) | booking
            )
        targets = []
        for user in home_users:
            user_bookings = bookings_by_user.get(user.id, empty_bookings)
            if user_bookings:
                # An empty personal calendar would only add noise to the
                # client of a user who organizes nothing.
                targets.append(
                    (
                        self._caldav_personal_path(config, user.login),
                        _("%(user)s (personal)", user=user.display_name),
                        user_bookings,
                        {
                            "calendar_type": "personal",
                            "user_id": user.id,
                        },
                    )
                )
            for booking_type in self._caldav_types_for_user(user, published_types):
                targets.append(
                    (
                        self._caldav_shared_path(config, user.login, booking_type),
                        booking_type.name,
                        bookings_by_type[booking_type.id],
                        {
                            "calendar_type": "shared",
                            "booking_type_id": booking_type.id,
                            "user_id": user.id,
                            "company_id": booking_type.company_id.id,
                        },
                    )
                )
        return targets

    # ------------------------------------------------------------------
    # iCalendar generation
    # ------------------------------------------------------------------

    def _caldav_uid_domain(self, config):
        """Host part of the UIDs of the published events.

        A UID outlives the server that minted it, so it is labelled with the
        host that users see: the public base URL when it is set, and the
        CalDAV server itself otherwise. The internal address of the engine is
        of no use to whoever meets the event somewhere else.
        """
        icp = self.env["ir.config_parameter"].sudo()
        for url in (
            icp.get_str(f"{ICP_PREFIX}public_base_url"),
            config["server_url"],
            icp.get_str("web.base.url"),
        ):
            host = urlsplit(url or "").hostname
            if host:
                return host
        return "odoo"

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

    def _caldav_archive_calendars(self, removed_paths):
        """Archive calendars whose collection (or a parent) was removed.

        Removing a calendar home removes the calendars inside it, so the
        registered calendars below a removed path are archived as well.
        """
        prefixes = {path.rstrip("/") for path in removed_paths if path}
        if not prefixes:
            return
        to_archive = self._caldav_registry().search(
            [("active", "=", True)],
        ).filtered(
            lambda calendar: any(
                calendar.path == prefix or calendar.path.startswith(f"{prefix}/")
                for prefix in prefixes
            )
        )
        to_archive.write({"active": False})

    def _caldav_clean_orphan_collections(self, client, config, targets, home_users):
        """Delete homes and calendars that Odoo no longer publishes.

        Only paths Odoo manages are touched: calendar homes named after a
        login of this database (or after the service login, which is where
        the collections of earlier versions live), and inside them the
        calendars named ``personal`` or ``shared-<id>``. Anything else found
        on the server is left alone.
        """
        deleted = []
        base_path = config["base_path"]
        # What each home should contain, as leaf names.
        wanted = {}
        for path, *_ignore in targets:
            home, _, leaf = path.rpartition("/")
            wanted.setdefault(home, set()).add(leaf)
        home_users = {user.login: user for user in home_users}
        for child in client.list_collections(base_path or "/"):
            login = child.removeprefix(base_path).strip("/")
            if "/" in login or not login:
                continue  # unexpected entry: not ours to manage
            if login not in home_users:
                known = (
                    self.env["res.users"]
                    .sudo()
                    .with_context(active_test=False)
                    .search_count([("login", "=", login)])
                )
                if login.casefold() == config["login"].casefold():
                    # The home of the account the sync engine logs in with,
                    # which is also where earlier versions published their
                    # calendars. Radicale recreates the home of the account on
                    # every request, so what is removed is what is inside it.
                    for grandchild in client.list_collections(child):
                        client.delete_collection(grandchild)
                        deleted.append(grandchild)
                elif known:
                    # Deactivated user or revoked key: the whole home is stale.
                    client.delete_collection(child)
                    deleted.append(child)
                continue
            home = child.rstrip("/")
            wanted_leaves = wanted.get(home, set())
            for grandchild in client.list_collections(child):
                leaf = grandchild.removeprefix(f"{home}/").strip("/")
                if not self._caldav_is_managed_leaf(leaf):
                    continue  # unexpected entry: not ours to manage
                if leaf not in wanted_leaves:
                    client.delete_collection(grandchild)
                    deleted.append(grandchild)
        return deleted

    @staticmethod
    def _caldav_is_managed_leaf(leaf):
        """Whether a calendar name inside a home belongs to Odoo."""
        if leaf == PERSONAL_LEAF:
            return True
        return leaf.startswith(SHARED_LEAF) and leaf[len(SHARED_LEAF) :].isdigit()

    def _caldav_cron_sync(self):
        """Cron entry point: publish all targets and clean orphans."""
        config = self._caldav_get_config()
        if not self._caldav_is_configured(config):
            _logger.debug("CalDAV sync disabled or not configured; skipping.")
            return
        client = self._caldav_client(config)
        failures = 0
        home_users = self._caldav_home_users(config)
        targets = self._caldav_targets(config, home_users)
        # Ensure the collection hierarchy exists: Radicale refuses to create
        # a collection under a missing parent (HTTP 409) or under a tagged
        # one (HTTP 403), so calendar homes are created as plain MKCOL
        # collections before their calendars. Homes are created even for
        # users with nothing to publish: it is the home what a client finds
        # when it authenticates, so without it there is nothing to subscribe.
        base_path = config["base_path"]
        if base_path:
            _logger.warning(
                "CalDAV: the root collection %s hides calendar homes from "
                "client discovery; leave the Root Collection empty unless "
                "your clients subscribe by URL.",
                base_path,
            )
        home_names = {
            self._caldav_home_path(config, user.login): user.name for user in home_users
        }
        try:
            if base_path:
                client.ensure_collection(base_path)
            for home in sorted(home_names):
                if client.ensure_collection(home):
                    # Label the home so clients browsing the tree find a
                    # human name instead of a bare login.
                    client.set_displayname(home, home_names[home])
        except (CaldavError, OSError) as error:
            _logger.error("CalDAV hierarchy creation failed: %s", error)
            raise UserError(
                _(
                    "Cannot create the CalDAV collection hierarchy: %(error)s",
                    error=error,
                )
            ) from error
        for path, display_name, bookings, origin in targets:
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
            deleted = self._caldav_clean_orphan_collections(
                client, config, targets, home_users
            )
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
