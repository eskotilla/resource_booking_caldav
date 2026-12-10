For general information on CalDAV, see
<https://en.wikipedia.org/wiki/CalDAV>.

To configure this module, you need to:

1. Go to *Settings* and enable *CalDAV Synchronization* under the
   *Resource Booking CalDAV* app.
2. Go to *Resource Bookings > Types*, open a booking type and enable
   *Publish via CalDAV* to share its calendar.
3. Generate an API key with the *CalDAV* scope for each user that needs
   to authenticate against the CalDAV server (*Preferences > Account
   Security > API Keys*). Only users holding such a key get a calendar
   home, because that key is precisely what lets a client sign in.
4. Point *CalDAV Server URL* at the CalDAV service. When the sync engine
   runs on the same host as the server, the direct loopback URL (e.g.
   ``http://127.0.0.1:5232``) is recommended; the engine then identifies
   itself with the *Service User* login only. A *Service Password* is
   only needed when the engine reaches the server through the reverse
   proxy instead, in which case it must be a valid *CalDAV* API key of
   the service user.
5. Set *Public URL* to the address calendar clients use. When the server
   is reached through a reverse proxy under a path prefix, that URL
   includes the prefix, e.g. ``https://caldav.example.com/caldav``. It is
   used to build the subscription URLs shown under *Resource Bookings >
   Configuration > CalDAV Calendars*, and the host of that URL is the one
   written in the UID of the published events.
6. Leave *Root Collection* empty. The calendar home of a user is the
   first-level collection named after their login, and a CalDAV server
   only answers ``calendar-home-set`` for a path without slashes: a root
   collection hides the homes from clients, which then sign in without
   finding a single calendar. The setting is only useful for a server
   whose collections are already nested under one and whose clients
   subscribe by URL; the scheduled task logs a warning when it is set.

The CalDAV server must be given rights that match this layout. Each
login may read its own home and the calendars inside it, and nothing
else; only the service account writes. With the ``from_file`` backend of
Radicale (paths are matched with ``re.fullmatch`` after stripping
slashes, and the first matching section wins):

.. code-block:: ini

    [Service account (sync engine)]
    user: odoo-service
    collection: .*
    permissions: rRwW

    [Root of the server]
    user: .+
    collection: ^$
    permissions: R

    [Calendar home of the user]
    user: (.+)
    collection: {0}
    permissions: R

    [Calendars inside the calendar home]
    user: (.+)
    collection: {0}/.*
    permissions: r

Capital letters apply to untagged collections (folders, and here the
calendar homes) and lower case ones to tagged collections (calendars).
While ``permit_delete_collection`` is ``True`` (the default), the letters
``d`` and ``D`` are *prohibitions*: keep them out of the service account,
or the scheduled task cannot remove the collections Odoo stops
publishing. Users carry read rights only, so they can neither create nor
change nor delete anything.
