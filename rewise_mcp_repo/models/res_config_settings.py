from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    mcp_repo_enabled = fields.Boolean(
        string="Repository code access",
        config_parameter="rewise_mcp_repo.enabled",
        default=False,
        help="Adds read-only repository tools to the MCP server. "
             "Repositories are configured under MCP Server → Repositories.",
    )
