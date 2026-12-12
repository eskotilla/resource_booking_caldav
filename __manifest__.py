# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Resource Booking CalDAV",
    "summary": "Optional CalDAV synchronization for resource bookings",
    "version": "20.0.2.0.0",
    "development_status": "Alpha",
    "category": "Appointments",
    "website": "https://github.com/eskotilla/resource_booking_caldav",
    "author": "Altha Studio",
    "maintainers": ["eskotilla"],
    "license": "AGPL-3",
    "application": False,
    "installable": True,
    "depends": ["resource_booking"],
    "data": [
        "security/ir.access.csv",
        "views/resource_booking_type_views.xml",
        "views/resource_booking_caldav_calendar_views.xml",
        "views/menuitems.xml",
        "views/res_config_settings_views.xml",
        "data/ir_cron_data.xml",
    ],
}
