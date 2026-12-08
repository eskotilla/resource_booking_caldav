# Copyright 2026 Altha Studio
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class ResUsersApikeysDescription(models.TransientModel):
    _inherit = "res.users.apikeys.description"

    scope = fields.Selection(
        selection_add=[("caldav", "CalDAV")], ondelete={"caldav": "set default"}
    )
