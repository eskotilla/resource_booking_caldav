=======================
Resource Booking CalDAV
=======================

.. |badge1| image:: https://img.shields.io/badge/maturity-Alpha-orange.png
    :target: https://odoo-community.org/page/development-status
    :alt: Alpha
.. |badge2| image:: https://img.shields.io/badge/license-AGPL--3-blue.png
    :target: http://www.gnu.org/licenses/agpl-3.0-standalone.html
    :alt: License: AGPL-3
.. |badge3| image:: https://img.shields.io/badge/github-eskotilla%2Fresource_booking_caldav-lightgray.png?logo=github
    :target: https://github.com/eskotilla/resource_booking_caldav
    :alt: eskotilla/resource_booking_caldav

|badge1| |badge2| |badge3|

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

**Table of contents**

.. contents::
   :local:

Installation
============

To install this module, you need to:

- Install this module; its dependencies are installed automatically.
- Have an external CalDAV server (e.g. Radicale) reachable by Odoo and
  by the calendar clients. Deploying that server is out of the scope of
  this module.
- Put the CalDAV server behind a reverse proxy that authenticates
  clients against this module's ``/caldav_auth`` endpoint (nginx
  ``auth_request``) and hands the authenticated login to the server in
  the ``X-Remote-User`` header (Radicale ``http_x_remote_user``
  backend). The synchronization engine talks to the CalDAV server
  directly as the service account and does not need the proxy.

Configuration
=============

For general information on CalDAV, see
`CalDAV <https://en.wikipedia.org/wiki/CalDAV>`__.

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

Usage
=====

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

Known issues / Roadmap
======================

- CalDAV publishing is read-only for external clients by design;
  two-way (client to Odoo) synchronization is out of scope.
- Deployment guidelines for the CalDAV server (Radicale) and its
  authentication proxy are documented outside the module.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/eskotilla/resource_booking_caldav/issues>`_. In case of trouble, please
check there first whether your issue has already been reported.

Credits
=======

Authors
-------

* Altha Studio

Contributors
------------

- Altha Studio

Maintainers
-----------

This module is maintained by `Altha Studio <https://www.althastudio.com>`__
and published as a standalone module, not as part of the OCA.

It extends ``resource_booking``, a module of the
`OCA/calendar <https://github.com/OCA/calendar>`__ project by Tecnativa,
which keeps its own authorship and AGPL-3 license.
