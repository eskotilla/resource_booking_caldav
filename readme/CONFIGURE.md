For general information on CalDAV, see
<https://en.wikipedia.org/wiki/CalDAV>.

To configure this module, you need to:

1. Go to *Settings* and enable *CalDAV Synchronization* under the
   *Resource Booking CalDAV* app.
2. Go to *Resource Bookings > Types*, open a booking type and enable
   *Publish via CalDAV* to share its calendar.
3. Generate an API key with the *CalDAV* scope for each user that needs
   to authenticate against the CalDAV server (*Preferences > Account
   Security > API Keys*).
4. Point *CalDAV Server URL* at the CalDAV service. When the sync engine
   runs on the same host as the server, the direct loopback URL (e.g.
   `http://127.0.0.1:5232`) is recommended; the engine then identifies
   itself with the *Service User* login only. A *Service Password* is
   only needed when the engine reaches the server through the reverse
   proxy instead, in which case it must be a valid *CalDAV* API key of
   the service user.
5. Set *Public URL* to the address calendar clients use. When the server
   is reached through a reverse proxy under a path prefix, that URL
   includes the prefix, e.g. `https://caldav.example.com/caldav`. It is
   only used to build the subscription URLs shown under *Resource
   Bookings > Configuration > CalDAV Calendars*; leave it empty to
   reuse *CalDAV Server URL*.
