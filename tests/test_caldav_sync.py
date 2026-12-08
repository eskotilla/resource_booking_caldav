# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest import mock

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.resource_booking.tests.common import create_test_data

from ..models import caldav_client, caldav_sync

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

# Realistic Radicale 3.x XML responses (namespaces matter).
PROPFIND_CHILDREN_XML = """<?xml version="1.0" encoding="utf-8"?>
<multistatus xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <response>
    <href>/odoo-service/shared/</href>
    <propstat>
      <prop><resourcetype><collection /></resourcetype></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/odoo-service/shared/11/</href>
    <propstat>
      <prop><resourcetype>
        <C:calendar /><collection />
      </resourcetype></prop>
      <status>HTTP/1.1 200 OK</status>
    </propstat>
  </response>
  <response>
    <href>/odoo-service/shared/11/some-event.ics</href>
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
    <href>/odoo-service/shared/11/event.ics</href>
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
    <href>/odoo-service/shared/11/dead.ics</href>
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

    def test_parse_child_collections(self):
        result = caldav_client._parse_child_collections(PROPFIND_CHILDREN_XML.encode())
        # Only calendar collections, not the parent nor the item.
        self.assertEqual(result, ["/odoo-service/shared/11"])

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
class TestCalDAVSync(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(
                cls.env.context,
                tracking_disable=True,
                no_reset_password=True,
                tz="UTC",
            )
        )
        create_test_data(cls)
        # Monday 2021-03-01 09:00 is within the Mon/MonTue availability.
        cls.monday_9am = "2021-03-01 09:00:00"

    def setUp(self):
        super().setUp()
        self.sync = self.env["resource.booking.caldav.sync"]
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_bool(f"{caldav_sync.ICP_PREFIX}sync_enabled", True)
        icp.set_str(f"{caldav_sync.ICP_PREFIX}server_url", "http://caldav.local")
        icp.set_str(f"{caldav_sync.ICP_PREFIX}service_password", "s3cret")

    def _make_booking(self, **values):
        vals = {
            "partner_ids": [(4, self.partner.id)],
            "start": self.monday_9am,
            "type_id": self.rbt.id,
            "user_id": self.users[0].id,
        }
        vals.update(values)
        return self.env["resource.booking"].create(vals)

    def _mock_client(self, server_items=None, children=None):
        patcher = mock.patch.object(caldav_sync, "CaldavClient")
        client_class = patcher.start()
        self.addCleanup(patcher.stop)
        client = client_class.return_value
        client.ensure_calendar.return_value = True
        client.query_events.return_value = server_items or {}
        client.list_collections.return_value = children or []
        return client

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
        self.rbt.caldav_published = True
        booking = self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        shared_path = f"/odoo-service/shared/{self.rbt.id}"
        personal_path = "/odoo-service/users/user_0"
        ensured = [call.args[0] for call in client.ensure_calendar.call_args_list]
        self.assertIn(shared_path, ensured)
        self.assertIn(personal_path, ensured)
        uid = f"resource-booking-{booking.id}@caldav.local"
        put_paths = [call.args[0] for call in client.put_event.call_args_list]
        self.assertEqual(sorted(put_paths), sorted([shared_path, personal_path]))
        put_uids = {call.args[1] for call in client.put_event.call_args_list}
        self.assertEqual(put_uids, {uid})

    def test_cron_skips_unpublished_and_canceled(self):
        # rbt is not published: no shared collection, but personal still syncs.
        booking = self._make_booking()
        client = self._mock_client()
        self.sync._caldav_cron_sync()
        shared_path = f"/odoo-service/shared/{self.rbt.id}"
        ensured = [call.args[0] for call in client.ensure_calendar.call_args_list]
        self.assertNotIn(shared_path, ensured)
        self.assertIn("/odoo-service/users/user_0", ensured)
        # Canceled bookings are not published anywhere.
        booking.action_cancel()
        client.put_event.reset_mock()
        client.query_events.return_value = {}
        self.sync._caldav_cron_sync()
        put_uids = {call.args[1] for call in client.put_event.call_args_list}
        self.assertNotIn(f"resource-booking-{booking.id}@caldav.local", put_uids)

    def test_cron_replaces_stale_events(self):
        self.rbt.caldav_published = True
        self._make_booking()
        shared_path = f"/odoo-service/shared/{self.rbt.id}"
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
        self.rbt.caldav_published = True
        booking = self._make_booking()
        shared_path = f"/odoo-service/shared/{self.rbt.id}"
        personal_path = "/odoo-service/users/user_0"
        client = self._mock_client(children=[shared_path, personal_path])
        # Unpublish the type and cancel the booking: both collections are orphans.
        self.rbt.caldav_published = False
        booking.action_cancel()
        self.sync._caldav_cron_sync()
        deleted = [call.args[0] for call in client.delete_collection.call_args_list]
        self.assertEqual(sorted(deleted), sorted([shared_path, personal_path]))

    def test_cron_does_not_touch_healthy_collections(self):
        self.rbt.caldav_published = True
        self._make_booking()
        client = self._mock_client(children=[f"/odoo-service/shared/{self.rbt.id}"])
        self.sync._caldav_cron_sync()
        client.delete_collection.assert_not_called()
