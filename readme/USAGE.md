To use this module, you need to:

1. Be a Resource Booking manager and publish a booking type calendar via
   CalDAV.
2. Sign in from a smartphone or calendar client with the *Public URL* of
   the server (or its address, e.g. ``caldav.example.com``), your Odoo
   login and a *CalDAV* scope API key as the password. The client
   discovers the calendar home on its own and lists the calendars inside
   it; nothing has to be typed by hand.
3. Subscribe to the calendars it offers (read-only).

Each user gets a home holding their own calendars:

``/<login>/personal``
    The bookings they organize, whatever the booking type: *Publish via
    CalDAV* only controls the shared calendars. It appears only when the
    user organizes something.

``/<login>/shared-<type id>``
    One copy per published booking type the user may see, following the
    access rights and record rules of booking types. A user without
    access to the bookings app gets the personal calendar only.

A client can only read ``/<its own login>/...``: the calendars of
different users are separate collections, so no shared calendar of
somebody else can leak. Revoking the API key, or deactivating the user,
removes their home and everything inside it.

The synchronization keeps a registry of what Odoo publishes, under
*Resource Bookings > Configuration > CalDAV Calendars*, where each line
is one calendar of one home. Each line shows the subscription URL, the
number of events on the server, when it was last synchronized and the
last error, if any. From there a manager can:

* *Synchronize now*: run a synchronization cycle for that calendar.
* *Verify on server*: compare the number of events stored in Odoo with
  the ones the CalDAV server actually holds.
* *Open URL*: open the calendar collection in a browser.

The list can be filtered with *My calendars* to keep only the calendars
of the current user, and grouped by *Calendar Home* to see one home with
all the calendars it holds.

Renaming a published booking type pushes its new name to the server on
the next cycle. Unpublishing a booking type, or a user no longer having
publishable bookings, removes the corresponding collection from the
server; its line is archived in the registry, and publishing that
collection again reuses the archived line instead of creating a
duplicate.

Regular users can read the list to find their own subscription URL;
synchronizing and verifying is reserved to managers, and each manager
only sees the calendars of their own companies.
