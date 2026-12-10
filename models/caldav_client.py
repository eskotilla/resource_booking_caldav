# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import xml.etree.ElementTree as ET
from urllib.parse import quote, urlsplit

import requests

# XML namespaces used by CalDAV/WebDAV clients and servers.
DAV_NS = "DAV:"
CALDAV_NS = "urn:ietf:params:xml:ns:caldav"

CALENDAR_QUERY_XML = """<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:"
                  xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <D:getetag/>
    <C:calendar-data/>
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR">
      <C:comp-filter name="VEVENT"/>
    </C:comp-filter>
  </C:filter>
</C:calendar-query>
"""

PROPFIND_CHILDREN_XML = """<?xml version="1.0" encoding="utf-8" ?>
<D:propfind xmlns:D="DAV:">
  <D:prop>
    <D:resourcetype/>
    <D:displayname/>
  </D:prop>
</D:propfind>
"""

PROPPATCH_DISPLAYNAME_XML = """<?xml version="1.0" encoding="utf-8" ?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <D:displayname>{displayname}</D:displayname>
    </D:prop>
  </D:set>
</D:propertyupdate>
"""


class CaldavError(Exception):
    """Unexpected HTTP response from the CalDAV server."""

    def __init__(self, method, path, status_code, body=""):
        self.method = method
        self.path = path
        self.status_code = status_code
        self.body = (body or "")[:200]
        super().__init__(f"{method} {path} -> HTTP {self.status_code}: {self.body}")


class CaldavClient:
    """Minimal CalDAV client for the Odoo -> CalDAV publishing engine.

    It only implements the operations the sync engine needs: managing
    calendar collections and their VEVENT items. The service identity is
    carried by the ``X-Remote-User`` header (what Radicale's
    ``http_x_remote_user`` backend reads); when a password is configured,
    HTTP Basic credentials are sent as well so the same client also works
    through a reverse proxy that validates them (nginx ``auth_request``
    against the ``/caldav_auth`` endpoint). Requests are bounded by a
    timeout and are not retried: the caller (a cron) retries on the next
    cycle.
    """

    def __init__(self, server_url, login, password, timeout=10.0):
        self.server_url = (server_url or "").rstrip("/")
        if not self.server_url:
            raise ValueError("CalDAV server_url is required")
        self.login = login
        self.password = password
        self.timeout = timeout

    @property
    def hostname(self):
        """Hostname of the configured server (used for stable UIDs)."""
        return urlsplit(self.server_url).hostname or "odoo"

    def _url(self, path):
        return self.server_url + path

    def _request(self, method, path, expect=(200,), **kwargs):
        kwargs.setdefault("timeout", self.timeout)
        headers = dict(kwargs.pop("headers", None) or {})
        # Radicale's http_x_remote_user backend takes the identity from
        # this header. Requests relayed by the reverse proxy get the
        # header overwritten with the identity validated by Odoo, so
        # sending it is safe in both topologies (direct connection and
        # through the proxy, where the Basic credentials are validated
        # instead).
        headers.setdefault("X-Remote-User", self.login)
        response = requests.request(
            method,
            self._url(path),
            auth=(self.login, self.password) if self.password else None,
            headers=headers,
            **kwargs,
        )
        if response.status_code not in expect:
            raise CaldavError(method, path, response.status_code, response.text)
        return response

    # Collections

    def ensure_collection(self, path):
        """Create an untagged (plain) collection if needed.

        Radicale 3.x refuses to nest collections under tagged ones, so
        folder-like parents must be created with MKCOL. Returns True if
        the collection was created in this call.
        """
        safe_path = self._safe_path(path)
        try:
            self._request(
                "MKCOL",
                safe_path,
                expect=(201,),
                headers={"Content-Type": "application/xml; charset=utf-8"},
                data=b"",
            )
        except CaldavError as error:
            if error.status_code == 405:  # already exists
                return False
            raise
        return True

    def ensure_calendar(self, path, displayname):
        """Create the calendar collection if needed and label it.

        Returns True if the collection was created in this call.
        """
        safe_path = self._safe_path(path)
        try:
            self._request(
                "MKCALENDAR",
                safe_path,
                expect=(201,),
                headers={"Content-Type": "text/calendar; charset=utf-8"},
                data=b"",
            )
        except CaldavError as error:
            # Radicale answers 409 with "resource-must-be-null" when the
            # collection already exists (405 on other servers).
            if error.status_code == 405 or (
                error.status_code == 409 and "resource-must-be-null" in error.body
            ):
                return False
            raise
        # Label the collection so CalDAV clients display it properly.
        self.set_displayname(path, displayname)
        return True

    def set_displayname(self, path, displayname):
        """Label an existing collection with PROPPATCH.

        Radicale keeps the display name given at creation time, so renaming
        the matching booking type needs an explicit PROPPATCH.
        """
        self._request(
            "PROPPATCH",
            self._safe_path(path),
            expect=(207,),
            headers={"Content-Type": "application/xml; charset=utf-8"},
            data=PROPPATCH_DISPLAYNAME_XML.format(
                displayname=_xml_escape(displayname)
            ).encode(),
        )

    def delete_collection(self, path):
        """Delete a calendar collection. Returns False if it does not exist."""
        try:
            # Radicale answers DELETE with 200 + multistatus, not 204.
            self._request("DELETE", self._safe_path(path), expect=(200, 204))
        except CaldavError as error:
            if error.status_code == 404:
                return False
            raise
        return True

    def list_collections(self, path):
        """List child calendar collection paths (PROPFIND depth 1).

        Returns a list of paths relative to the server root. Missing
        parents are treated as empty.
        """
        safe_path = self._safe_path(path)
        try:
            response = self._request(
                "PROPFIND",
                safe_path,
                expect=(207,),
                headers={
                    "Depth": "1",
                    "Content-Type": "application/xml; charset=utf-8",
                },
                data=PROPFIND_CHILDREN_XML.encode(),
            )
        except CaldavError as error:
            if error.status_code == 404:
                return []
            raise
        return _parse_child_collections(response.content, safe_path)

    # Items

    def query_events(self, path):
        """Return {uid: vcalendar-content} for all VEVENTs of a collection."""
        response = self._request(
            "REPORT",
            self._safe_path(path),
            expect=(207,),
            headers={
                "Depth": "1",
                "Content-Type": "application/xml; charset=utf-8",
            },
            data=CALENDAR_QUERY_XML.encode(),
        )
        return _parse_calendar_query(response.content)

    def put_event(self, path, uid, content):
        """Create or replace a VEVENT item (full VCALENDAR document)."""
        item_path = f"{path.rstrip('/')}/{quote(uid, safe='@._-')}.ics"
        self._request(
            "PUT",
            item_path,
            expect=(201, 204),
            headers={"Content-Type": "text/calendar; charset=utf-8"},
            data=content.encode("utf-8"),
        )

    def delete_event(self, path, uid):
        """Delete a VEVENT item. Returns False if it does not exist."""
        item_path = f"{path.rstrip('/')}/{quote(uid, safe='@._-')}.ics"
        try:
            # Radicale answers DELETE with 200 + multistatus, not 204.
            self._request("DELETE", item_path, expect=(200, 204))
        except CaldavError as error:
            if error.status_code == 404:
                return False
            raise
        return True

    def _safe_path(self, path):
        """Normalize a collection path (must be absolute, no trailing /)."""
        path = "/" + path.strip("/")
        return path


def _xml_escape(text):
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _parse_child_collections(content, path=""):
    """Extract the hrefs of the child collections of a PROPFIND response.

    Both kinds of child are returned: the calendar homes, which are plain
    collections (and principals), and the calendars inside them, which carry
    the resourcetype of the CalDAV namespace. ``path`` is the collection the
    request was made on, which the server lists together with its children.
    """
    root = ET.fromstring(content)
    dav = f"{{{DAV_NS}}}"
    caldav = f"{{{CALDAV_NS}}}"
    requested = path.strip("/")
    result = []
    for response in root.iter(f"{dav}response"):
        href = response.findtext(f"{dav}href") or ""
        propstat = response.find(f"{dav}propstat")
        if propstat is None:
            continue
        res_type = propstat.find(f".//{dav}resourcetype")
        if res_type is None:
            continue
        is_collection = any(
            child.tag in (f"{dav}collection", f"{dav}calendar", f"{caldav}calendar")
            for child in res_type
        )
        if is_collection and href.strip("/") and href.strip("/") != requested:
            result.append("/" + href.strip("/"))
    return result


def _parse_calendar_query(content):
    """Extract {uid: vcalendar} from a calendar-query REPORT response."""
    root = ET.fromstring(content)
    dav = f"{{{DAV_NS}}}"
    caldav = f"{{{CALDAV_NS}}}"
    result = {}
    for response in root.iter(f"{dav}response"):
        # Skip dead properties and error responses. Status strings look
        # like "HTTP/1.1 200 OK".
        status = response.findtext(f".//{dav}status")
        if status and " 200 " not in status:
            continue
        prop = response.find(f".//{dav}prop")
        if prop is None:
            continue
        vcalendar = prop.findtext(f"{caldav}calendar-data")
        if not vcalendar:
            continue
        uid = None
        for line in vcalendar.splitlines():
            if line.startswith("UID:"):
                uid = line[4:].strip()
                break
        if uid:
            result[uid] = vcalendar
    return result
