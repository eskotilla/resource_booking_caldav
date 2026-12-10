# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests.common import TransactionCase, tagged

from ..models import caldav_client, caldav_sync
from .common import CalDAVSyncTest

STALE_UID = "stale-uid@example.com"
STALE_VCALENDAR = (
    "BEGIN:VCALENDAR\r\n"
    "BEGIN:VEVENT\r\n"
    f"UID:{STALE_UID}\r\n"
    "DTSTAMP:20210101T000000Z\r\n"
    "SUMMARY:Stale\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)

# Realistic Radicale 3.x XML responses (namespaces matter). A depth-1 PROPFIND
# lists the collection it was made on together with its children. The calendar
# home of a user is a first-level plain collection, which is what makes it a
# principal that calendar clients can discover.
PROPFIND_ROOT_XML = """<?xml version="1.0" encoding="utf-8"?>
<multistatus xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <response>
    <href>/</href>
    <propstat>
      <prop><resourcetype><collection /></resourcetype></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/jdoe/</href>
    <propstat>
      <prop><resourcetype><principal /><collection /></resourcetype>
      <displayname>Jane Doe</displayname></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/odoo-service/</href>
    <propstat>
      <prop><resourcetype><principal /><collection /></resourcetype></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
</multistatus>
"""

PROPFIND_HOME_XML = """<?xml version="1.0" encoding="utf-8"?>
<multistatus xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <response>
    <href>/jdoe/</href>
    <propstat>
      <prop><resourcetype><principal /><collection /></resourcetype></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/jdoe/shared-11/</href>
    <propstat>
      <prop><resourcetype><C:calendar /><collection /></resourcetype></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/jdoe/shared-11/some-event.ics</href>
    <propstat>
      <prop><resourcetype /></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
</multistatus>
"""

CALENDAR_QUERY_XML = """<?xml version="1.0" encoding="utf-8"?>
<multistatus xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <response>
    <href>/jdoe/shared-11/event.ics</href>
    <propstat>
      <prop>
        <C:calendar-data>BEGIN:VCALENDAR
BEGIN:VEVENT
UID:event-1@example.com
SUMMARY:Hi
END:VEVENT
END:VCALENDAR</C:calendar-data>
      </prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/jdoe/shared-11/dead.ics</href>
    <propstat>
      <prop><status>HTTP/1.1 404 Not Found</status></prop>
    </propstat>
  </response>
</multistatus>
"""


class TestCalDAVClientParsers(TransactionCase):
    """Unit tests for the WebDAV response parsers.

    The sync engine tests mock the client, so these parsers are covered
    here with realistic Radicale response bodies.
    """

    def test_parse_child_collections_of_the_root(self):
        result = caldav_client._parse_child_collections(PROPFIND_ROOT_XML.encode(), "/")
        # Calendar homes are plain collections: the cleanup has to see them to
        # remove the home of a user without a key.
        self.assertEqual(result, ["/jdoe", "/odoo-service"])

    def test_parse_child_collections_of_a_home(self):
        result = caldav_client._parse_child_collections(
            PROPFIND_HOME_XML.encode(), "/jdoe"
        )
        # The calendar inside the home: neither the home itself, which the
        # server lists together with its children, nor its events.
        self.assertEqual(result, ["/jdoe/shared-11"])

    def test_parse_calendar_query(self):
        result = caldav_client._parse_calendar_query(CALENDAR_QUERY_XML.encode())
        self.assertEqual(
            result,
            {
                "event-1@example.com": (
                    "BEGIN:VCALENDAR\nBEGIN:VEVENT\n"
                    "UID:event-1@example.com\nSUMMARY:Hi\n"
                    "END:VEVENT\nEND:VCALENDAR"
                )
            },
        )


@tagged("post_install", "-at_install")
class TestCalDAVSync(CalDAVSyncTest):
    # ------------------------------------------------------------------
    # ICS generation
    # ------------------------------------------------------------------

    def test_ics_generation(self):
        booking = self._make_booking(name="Team sync, weekly")
        config = self.sync._caldav_get_config()
        ics = self.sync._caldav_ics_for_booking(booking, config)
        self.assertIn(f"UID:resource-booking-{booking.id}@caldav.local", ics)
        # RFC 5545 comma escaping in SUMMARY.
        self.assertIn("SUMMARY:Team sync\\, weekly", ics)
        # UTC conversion (test env tz is UTC).
        self.assertIn("DTSTART:20210301T090000Z", ics)
        self.assertIn("DTEND:20210301T093000Z", ics)
        # Scheduled (not confirmed) bookings are tentative.
        self.assertIn("STATUS:TENTATIVE", ics)

    def test_uid_uses_the_public_host(self):
        """UIDs are labelled with the host users see, not the engine host."""
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_str(
            f"{caldav_sync.ICP_PREFIX}public_base_url",
            "https://agenda.example.com/caldav",
        )
        config = self.sync._caldav_get_config()
        booking = self._make_booking()
        self.assertEqual(
            self.sync._caldav_booking_uid(booking, config),
            f"resource-booking-{booking.id}@agenda.example.com",
        )

    def test_fingerprint_ignores_volatile_properties(self):
        booking = self._make_booking()
        config = self.sync._caldav_get_config()
        ics = self.sync._caldav_ics_for_booking(booking, config)
        other = ics.replace(
            next(line for line in ics.splitlines() if line.startswith("DTSTAMP:")),
            "DTSTAMP:20200101T000000Z",
        )
        self.assertEqual(
            self.sync._caldav_fingerprint(ics),
            self.sync._caldav_fingerprint(other),
        )
        moved = ics.replace("DTSTART:20210301T090000Z", "DTSTART:20210301T100000Z")
        self.assertNotEqual(
            self.sync._caldav_fingerprint(ics),
            self.sync._caldav_fingerprint(moved),
        )

    def test_fingerprint_normalizes_line_endings(self):
        # XML parsers translate CRLF to LF when reading calendar-data from
        # a REPORT response: the server copy must fingerprint the same as
        # the locally generated CRLF copy, or every sync would republish.
        booking = self._make_booking()
        config = self.sync._caldav_get_config()
        ics = self.sync._caldav_ics_for_booking(booking, config)
        lf_version = ics.replace("\r\n", "\n")
        self.assertNotEqual(ics, lf_version)
        self.assertEqual(
            self.sync._caldav_fingerprint(ics),
            self.sync._caldav_fingerprint(lf_version),
        )

    def test_fingerprint_ignores_property_order(self):
        # Radicale reorders properties when re-serializing items: the
        # fingerprint must not depend on the property order.
        booking = self._make_booking()
        config = self.sync._caldav_get_config()
        ics = self.sync._caldav_ics_for_booking(booking, config)
        lines = ics.split("\r\n")
        start = lines.index("BEGIN:VEVENT")
        end = lines.index("END:VEVENT")
        # Unfold logical lines first so the reordering stays well-formed
        # even when a property value was folded.
        body = []
        for line in lines[start + 1 : end]:
            if line[:1] in (" ", "\t") and body:
                body[-1] += line[1:]
            else:
                body.append(line)
        reordered = lines[: start + 1] + sorted(body) + lines[end:]
        self.assertEqual(
            self.sync._caldav_fingerprint(ics),
            self.sync._caldav_fingerprint("\r\n".join(reordered)),
        )

    def test_fingerprint_ignores_folding(self):
        # The server may fold long lines differently: unfolding both
        # copies must produce the same fingerprint.
        booking = self._make_booking(name="X" * 100)
        config = self.sync._caldav_get_config()
        ics = self.sync._caldav_ics_for_booking(booking, config)
        unfolded = ics.replace("\r\n ", "")
        self.assertNotEqual(ics, unfolded)
        self.assertEqual(
            self.sync._caldav_fingerprint(ics),
            self.sync._caldav_fingerprint(unfolded),
        )

    # ------------------------------------------------------------------
    # Cron engine
    # ------------------------------------------------------------------

    def test_cron_noop_when_disabled(self):
        self.env["ir.config_parameter"].sudo().set_bool(
            f"{caldav_sync.ICP_PREFIX}sync_enabled", False
        )
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        client.ensure_calendar.assert_not_called()
        client.put_event.assert_not_called()

    def test_cron_publishes_shared_and_personal(self):
        user = self.users[0]
        self._grant_caldav_access(user)
        self.rbt.caldav_published = True
        booking = self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        shared_path = self._shared(user, self.rbt)
        personal_path = self._personal(user)
        homes = [call.args[0] for call in client.ensure_collection.call_args_list]
        # The home is a plain collection, created before its calendars.
        self.assertEqual(homes, [self._home(user)])
        ensured = [call.args[0] for call in client.ensure_calendar.call_args_list]
        self.assertIn(shared_path, ensured)
        self.assertIn(personal_path, ensured)
        uid = f"resource-booking-{booking.id}@caldav.local"
        put_paths = [call.args[0] for call in client.put_event.call_args_list]
        self.assertEqual(sorted(put_paths), sorted([shared_path, personal_path]))
        put_uids = {call.args[1] for call in client.put_event.call_args_list}
        self.assertEqual(put_uids, {uid})

    def test_cron_creates_a_home_for_every_key_holder(self):
        """A user with a key gets a home even with nothing to publish.

        The home is what a client finds when it authenticates, so it has to
        exist before there is any calendar inside it.
        """
        user = self.users[0]
        self._grant_caldav_access(user)
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        self.assertEqual(
            [call.args[0] for call in client.ensure_collection.call_args_list],
            [self._home(user)],
        )
        client.ensure_calendar.assert_not_called()
        # The home is labeled with the name of its owner.
        self.assertIn(
            (self._home(user), user.display_name),
            [call.args for call in client.set_displayname.call_args_list],
        )

    def test_cron_copies_shared_calendars_per_home(self):
        """One copy of a published type per user allowed to see it."""
        for user in self.users[:2]:
            self._grant_caldav_access(user)
        self.rbt.caldav_published = True
        booking = self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        uid = f"resource-booking-{booking.id}@caldav.local"
        put_paths = sorted(call.args[0] for call in client.put_event.call_args_list)
        # The booking of users[0] lands on both shared copies, and once on
        # the personal calendar of its organizer.
        self.assertEqual(
            put_paths,
            sorted(
                [
                    self._shared(self.users[0], self.rbt),
                    self._shared(self.users[1], self.rbt),
                    self._personal(self.users[0]),
                ]
            ),
        )
        put_uids = {call.args[1] for call in client.put_event.call_args_list}
        self.assertEqual(put_uids, {uid})

    def test_cron_publishes_no_shared_copy_without_booking_access(self):
        """Users who cannot read the booking type get no copy of it."""
        organizer = self.users[0]
        self._grant_caldav_access(organizer)
        # A user with a key, but without access to the bookings app.
        outsider = self.users[1]
        self._grant_caldav_key(outsider)
        self.rbt.caldav_published = True
        self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        ensured = [call.args[0] for call in client.ensure_calendar.call_args_list]
        self.assertIn(self._shared(organizer, self.rbt), ensured)
        self.assertNotIn(self._shared(outsider, self.rbt), ensured)
        # The outsider still gets a home, so they can sign in with no
        # calendars inside it.
        self.assertIn(self._home(outsider), [call.args[0] for call in
                                            client.ensure_collection.call_args_list])

    def test_cron_skips_unpublished_and_canceled(self):
        # rbt is not published: no shared collection, but personal still syncs.
        user = self.users[0]
        self._grant_caldav_access(user)
        booking = self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        ensured = [call.args[0] for call in client.ensure_calendar.call_args_list]
        self.assertNotIn(self._shared(user, self.rbt), ensured)
        self.assertIn(self._personal(user), ensured)
        # Canceled bookings are not published anywhere.
        booking.action_cancel()
        client.put_event.reset_mock()
        client.query_events.return_value = {}
        self.sync._caldav_cron_sync()
        put_uids = {call.args[1] for call in client.put_event.call_args_list}
        self.assertNotIn(f"resource-booking-{booking.id}@caldav.local", put_uids)
        # With no bookings left, the personal calendar becomes an orphan.
        client = self._mock_client(
            children={"/": [self._home(user)], self._home(user): [self._personal(user)]}
        )
        self.sync._caldav_cron_sync()
        deleted = [call.args[0] for call in client.delete_collection.call_args_list]
        self.assertEqual(deleted, [self._personal(user)])

    def test_cron_replaces_stale_events(self):
        user = self.users[0]
        self._grant_caldav_access(user)
        self.rbt.caldav_published = True
        self._make_booking()
        shared_path = self._shared(user, self.rbt)
        client = self._mock_client()
        client.query_events.side_effect = lambda path: (
            {STALE_UID: STALE_VCALENDAR} if path == shared_path else {}
        )
        self.sync._caldav_cron_sync()
        deleted = [call.args for call in client.delete_event.call_args_list]
        self.assertEqual(deleted, [(shared_path, STALE_UID)])

    def test_cron_idempotent_after_server_roundtrip(self):
        # The server copy comes back with LF line endings (XML parsers
        # normalize CRLF): an unchanged booking must not be republished.
        self._grant_caldav_access(self.users[0])
        self.rbt.caldav_published = True
        booking = self._make_booking()
        config = self.sync._caldav_get_config()
        uid = f"resource-booking-{booking.id}@caldav.local"
        server_ics = self.sync._caldav_ics_for_booking(booking, config).replace(
            "\r\n", "\n"
        )
        client = self._mock_client(server_items={uid: server_ics})
        self.sync._caldav_cron_sync()
        client.put_event.assert_not_called()
        client.delete_event.assert_not_called()

    def test_cron_cleans_orphan_collections(self):
        user = self.users[0]
        self._grant_caldav_access(user)
        self.rbt.caldav_published = True
        booking = self._make_booking()
        self._mock_client()
        self.sync._caldav_cron_sync()
        # Unpublish the type and cancel the booking: both calendars are
        # orphans, but the home stays (it belongs to the user, not to a type).
        self.rbt.caldav_published = False
        booking.action_cancel()
        client = self._mock_client(
            children={
                "/": [self._home(user)],
                self._home(user): [
                    self._shared(user, self.rbt),
                    self._personal(user),
                ],
            }
        )
        self.sync._caldav_cron_sync()
        deleted = sorted(
            call.args[0] for call in client.delete_collection.call_args_list
        )
        self.assertEqual(
            deleted, sorted([self._shared(user, self.rbt), self._personal(user)])
        )

    def test_cron_removes_the_home_of_a_revoked_key(self):
        """A key that disappears takes the whole calendar home with it."""
        user = self.users[0]
        self._grant_caldav_access(user)
        self.rbt.caldav_published = True
        self._make_booking()
        self._mock_client()
        self.sync._caldav_cron_sync()
        self._revoke_caldav_keys()
        client = self._mock_client(children={"/": [self._home(user)]})
        self.sync._caldav_cron_sync()
        deleted = [call.args[0] for call in client.delete_collection.call_args_list]
        self.assertEqual(deleted, [self._home(user)])

    def test_cron_removes_the_collections_of_the_previous_layout(self):
        """The home of the service account stays, its contents do not."""
        login = self.sync._caldav_get_config()["login"]
        service_home = f"/{login}"
        client = self._mock_client(
            children={
                "/": [service_home],
                service_home: [
                    f"{service_home}/shared",
                    f"{service_home}/shared-1",
                ],
            }
        )
        self.sync._caldav_cron_sync()
        deleted = [call.args[0] for call in client.delete_collection.call_args_list]
        # Radicale recreates the home of the account the engine logs in with on
        # every request, so what is removed is what earlier versions published
        # inside it, whatever it is called.
        self.assertEqual(
            deleted, [f"{service_home}/shared", f"{service_home}/shared-1"]
        )

    def test_cron_does_not_touch_healthy_collections(self):
        user = self.users[0]
        self._grant_caldav_access(user)
        self.rbt.caldav_published = True
        self._make_booking()
        client = self._mock_client(
            children={
                "/": [self._home(user)],
                self._home(user): [self._shared(user, self.rbt)],
            }
        )
        self.sync._caldav_cron_sync()
        client.delete_collection.assert_not_called()

    def test_cron_leaves_foreign_collections_alone(self):
        """Only the collections Odoo manages are candidates for deletion."""
        user = self.users[0]
        self._grant_caldav_access(user)
        home = self._home(user)
        client = self._mock_client(
            children={
                "/": [home, "/someone-else"],
                home: [f"{home}/handmade", f"{home}/shared-999999"],
            }
        )
        self.sync._caldav_cron_sync()
        deleted = [
            call.args[0] for call in client.delete_collection.call_args_list
        ]
        # The copy of a deleted booking type is Odoo's to remove; a hand-made
        # calendar and the home of another login are not.
        self.assertEqual(deleted, [f"{home}/shared-999999"])
