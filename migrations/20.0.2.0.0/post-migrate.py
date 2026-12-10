# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

_logger = logging.getLogger(__name__)

ICP_PREFIX = "resource_booking_caldav."
LEGACY_BASE_PATH = "/odoo-service"


def migrate(cr, version):
    """Keep the CalDAV service reachable by calendar clients.

    A root collection would move calendar homes one level down, where no client
    finds them: the discovery requests of a client are answered with the
    location of the home, and Radicale only does so for a first-level path.
    Only the default of the previous layout is removed, any other value was set
    on purpose and is left for the administrator to decide about.
    """
    cr.execute(
        "DELETE FROM ir_config_parameter "
        "WHERE key = %s AND value = %s",
        (f"{ICP_PREFIX}base_path", LEGACY_BASE_PATH),
    )
    if cr.rowcount:
        _logger.info(
            "resource_booking_caldav: removed the root collection %s; calendar "
            "homes now live at the root of the CalDAV server.",
            LEGACY_BASE_PATH,
        )
    cr.execute(
        "SELECT 1 FROM ir_config_parameter WHERE key = %s LIMIT 1",
        (f"{ICP_PREFIX}base_path",),
    )
    if cr.fetchone():
        _logger.warning(
            "resource_booking_caldav: a root collection is still configured. "
            "Calendar clients will not discover their calendars through it: "
            "clear it in Settings unless every client subscribes by URL.",
        )
