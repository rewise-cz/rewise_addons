import logging

from odoo import api, models
from odoo.addons.mn_mcp_server.models.mcp_engine import McpForbidden

from .mcp_repo import McpRepoError

_logger = logging.getLogger(__name__)

REPO_TOOLS = {"repo_list", "repo_tree", "repo_read_file", "repo_search"}

ENABLED_PARAM = "rewise_mcp_repo.enabled"


def _schema(required, properties):
    return {"type": "object", "required": list(required), "properties": properties}


class McpEngine(models.AbstractModel):
    _inherit = "mn.mcp.engine"

    # ------------------------------------------------------------------
    # tools/list
    # ------------------------------------------------------------------
    @api.model
    def _builtin_tools(self):
        tools = super()._builtin_tools()
        repo_hint = (
            "Repositories are configured in Odoo under MCP Server → "
            "Repositories; each has a label used as the 'repo' argument and "
            "notes explaining what code lives there."
        )
        tools.extend([
            {"name": "repo_list",
             "description": "List configured GitHub repositories. " + repo_hint,
             "inputSchema": _schema((), {})},
            {"name": "repo_tree",
             "description": "List a directory of a configured repository. "
                            "Use repo_list first to learn the repo labels.",
             "inputSchema": _schema(("repo",), {
                 "repo": {"type": "string"},
                 "path": {"type": "string"},
                 "ref": {"type": "string"}})},
            {"name": "repo_read_file",
             "description": "Read one source file from a configured repository. "
                            "Content is capped at 100000 characters.",
             "inputSchema": _schema(("repo", "path"), {
                 "repo": {"type": "string"},
                 "path": {"type": "string"},
                 "ref": {"type": "string"}})},
            {"name": "repo_search",
             "description": "GitHub code search inside a configured repository. "
                            "Returns up to 20 matching file paths.",
             "inputSchema": _schema(("repo", "query"), {
                 "repo": {"type": "string"},
                 "query": {"type": "string"}})},
        ])
        for tool in tools:
            if tool["name"] in REPO_TOOLS:
                tool["annotations"] = {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                }
        return tools

    # ------------------------------------------------------------------
    # tools/call
    # ------------------------------------------------------------------
    def _builtin_call(self, key, env, name, a):
        if name not in REPO_TOOLS:
            return super()._builtin_call(key, env, name, a)

        if not self._repo_enabled():
            raise McpForbidden("Repository access is disabled in settings")
        if not getattr(key, "perm_repo", False):
            raise McpForbidden("Repo access flag missing on this key")
        if not key.perm_read:
            raise McpForbidden("perm_read missing")

        try:
            if name == "repo_list":
                repos = env["mn.mcp.repo"].search([])
                return self._content({
                    "repositories": [repo_id.gh_info() for repo_id in repos],
                })
            repo_id = self._repo_by_name(env, a.get("repo"))
            if name == "repo_tree":
                return self._content({
                    "entries": repo_id.gh_tree(a.get("path") or "",
                                               ref=a.get("ref") or None),
                })
            if name == "repo_read_file":
                return self._content(
                    repo_id.gh_read_file(a.get("path") or "",
                                         ref=a.get("ref") or None))
            if name == "repo_search":
                query = (a.get("query") or "").strip()
                if not query:
                    raise McpForbidden("Missing 'query'")
                return self._content({
                    "matches": repo_id.gh_search(query),
                })
        except McpRepoError as error:
            return self._content({"error": str(error)})
        raise McpForbidden("Unknown repo tool '%s'" % name)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @api.model
    def _repo_enabled(self):
        value = self.env["ir.config_parameter"].sudo().get_param(
            ENABLED_PARAM, default="False")
        return str(value).lower() in ("true", "1", "yes", "on")

    @api.model
    def _repo_by_name(self, env, name):
        name = (name or "").strip()
        if not name:
            raise McpForbidden("Missing 'repo' — call repo_list first")
        repo_id = env["mn.mcp.repo"].search(
            [("name", "=", name), ("active", "=", True)], limit=1)
        if not repo_id:
            raise McpForbidden("Repository '%s' is not configured" % name)
        return repo_id
