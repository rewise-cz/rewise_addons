{
    "name": "Rewise MCP: GitHub Repository Access",
    "summary": "Read-only access to GitHub repositories for the MCP AI agent",
    "description": """
Extends mn_mcp_server with read-only repository tools.

Repositories (URL + token) are configured under MCP Server → Repositories
and can be switched on/off in Settings. When enabled, the AI agent gets
four extra tools: repo_list, repo_tree, repo_read_file and repo_search,
so it can answer questions about custom module code, not only live data.

Access is gated per API key with the "Repo access" flag. Every call goes
through the GitHub API with the repository token; no local filesystem
is touched.
""",
    "version": "19.0.1.0.0",
    "category": "Tools",
    "author": "Rewise",
    "license": "LGPL-3",
    "depends": ["mn_mcp_server"],
    "data": [
        "security/ir.model.access.csv",
        "views/mcp_repo_views.xml",
        "views/mcp_api_key_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": False,
}
