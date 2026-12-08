from odoo import api, fields, models


class McpApiKey(models.Model):
    _inherit = "mn.mcp.api_key"

    perm_repo = fields.Boolean(
        string="Repo access",
        default=False,
        tracking=True,
        help="Allow this key to use the repository tools "
             "(repo_list, repo_tree, repo_read_file, repo_search).",
    )

    # --- one-click connection helper (ChatGPT / Codex) --------------------
    chatgpt_config = fields.Text(
        string="Client config (ChatGPT)", compute="_compute_chatgpt_config")

    @api.depends("token", "connect_url")
    def _compute_chatgpt_config(self):
        for r in self:
            tok = r.token or "PASTE-YOUR-TOKEN-HERE"
            url = r.connect_url or "/mcp"
            r.chatgpt_config = (
                "# ~/.codex/config.toml\n"
                "[mcp_servers.odoo]\n"
                'url = "%s?key=%s"\n'
            ) % (url, tok)
