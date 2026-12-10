This module adds optional CalDAV support to the Resource Bookings app
(`resource_booking`), publishing booking calendars to a CalDAV server
(e.g. Radicale) so smartphones and other calendar clients can sync them:

* A calendar home per user, a first-level collection named after their
  login, which is what calendar clients discover when they sign in.
* A personal calendar inside that home, holding the bookings the user
  organizes.
* A read-only copy of each booking type flagged with *Publish via
  CalDAV* that the user is allowed to see, so the clients of a user only
  ever read ``/<their own login>/...``.

Odoo remains the source of truth: synchronization goes from Odoo to
CalDAV only, and external clients get read-only access. Authentication
uses Odoo API keys with the dedicated `caldav` scope, added to the API
key wizard by this module.
