# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Forget the calendars registered by the previous collection layout.

    Calendar clients only list the calendars held by a principal, and Radicale
    only treats first-level collections as principals, so published calendars
    now live on ``/<login>/personal`` and ``/<login>/shared-<id>`` instead of
    the ``<root>/shared`` and ``<root>/users`` folders. The registry is a
    mirror of what the server holds, and the collections of the old layout are
    removed from it by the next synchronization: the lines are therefore
    dropped here and rebuilt with the paths of the new layout.
    """
    cr.execute("DELETE FROM resource_booking_caldav_calendar")
    _logger.info(
        "resource_booking_caldav: forgot %s calendar(s) of the previous "
        "collection layout; the next synchronization publishes them again in "
        "the calendar home of every user.",
        cr.rowcount,
    )
