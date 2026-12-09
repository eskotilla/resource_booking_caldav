This module adds optional CalDAV support to the Resource Bookings app
(`resource_booking`), publishing booking calendars to a CalDAV server
(e.g. Radicale) so smartphones and other calendar clients can sync them:

* A personal calendar per user, holding the bookings that user organizes.
* A read-only shared calendar per booking type flagged with *Publish via
  CalDAV*.

Odoo remains the source of truth: synchronization goes from Odoo to
CalDAV only, and external clients get read-only access. Authentication
uses Odoo API keys with the dedicated `caldav` scope, added to the API
key wizard by this module.
