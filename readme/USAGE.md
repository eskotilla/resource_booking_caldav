To use this module, you need to:

1. Be a Resource Booking manager and publish a booking type calendar via
   CalDAV.
2. Connect a smartphone or calendar client to the CalDAV server using
   your Odoo login and a *CalDAV* scope API key as the password.
3. Subscribe to the published calendars (read-only).

The synchronization keeps a registry of what Odoo publishes, under
*Resource Bookings > Configuration > CalDAV Calendars*. Each line shows
the subscription URL, the number of events on the server, when the
calendar was last synchronized and the last error, if any. From there a
manager can:

* *Synchronize now*: run a synchronization cycle for that calendar.
* *Verify on server*: compare the number of events stored in Odoo with
  the ones the CalDAV server actually holds.
* *Open URL*: open the calendar collection in a browser.

A personal calendar holds the bookings its user organizes, whatever the
booking type: *Publish via CalDAV* only controls the shared calendar.

Renaming a published booking type pushes its new name to the server on
the next cycle. Unpublishing a booking type, or a user no longer having
publishable bookings, removes the corresponding collection from the
server; its line is archived in the registry, and publishing that
collection again reuses the archived line instead of creating a
duplicate.

Regular users can read the list to find their own subscription URL;
synchronizing and verifying is reserved to managers, and each manager
only sees the calendars of their own companies.
