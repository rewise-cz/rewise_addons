import base64
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

GH_API = "https://api.github.com"
GH_TIMEOUT = 15
MAX_FILE_CHARS = 100000

URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)"
    r"(?:\.git)?(?:/(?:tree|blob)/[\w.-]+)?/?$"
)


class McpRepo(models.Model):
    _name = "mn.mcp.repo"
    _description = "MCP GitHub Repository"
    _order = "sequence, name"

    name = fields.Char(
        string="Label",
        required=True,
        help="Name the AI agent uses in repo tools, e.g. 'rewise_addons'.",
    )
    url = fields.Char(
        string="Repository URL",
        required=True,
        help="https://github.com/owner/repository — optionally with /tree/branch.",
    )
    branch = fields.Char(
        string="Branch",
        help="Optional. Empty = the repository default branch.",
    )
    token = fields.Char(
        string="Read token",
        help="GitHub token with read access to the repository "
             "(fine-grained PAT, Contents: Read). Stored in clear text because "
             "it is needed on every GitHub call — restrict this menu to "
             "administrators.",
    )
    notes = fields.Text(
        string="Notes for the AI",
        help="Shown to the AI agent in repo_list. Describe what lives in this "
             "repository, e.g. 'custom Odoo addons: rewise_mrp, rewise_mrp_import'.",
    )
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)

    _name_uniq = models.Constraint("unique(name)", "Repository labels must be unique.")

    # ------------------------------------------------------------------
    # URL parsing
    # ------------------------------------------------------------------
    def _owner_repo(self):
        """Extract (owner, repo) from the configured URL."""
        self.ensure_one()
        match = URL_RE.match((self.url or "").strip())
        if not match:
            raise ValidationError(
                _("'%s' is not a valid GitHub repository URL. "
                  "Expected https://github.com/owner/repository.", self.url)
            )
        return match.group("owner"), match.group("repo")

    @api.constrains("url")
    def _check_url(self):
        for repo_id in self:
            repo_id._owner_repo()

    @api.constrains("token")
    def _check_token(self):
        for repo_id in self:
            if not (repo_id.token or "").strip():
                raise ValidationError(
                    _("Repository '%s' has no read token.", repo_id.name)
                )

    # ------------------------------------------------------------------
    # GitHub HTTP client
    # ------------------------------------------------------------------
    def _gh_request(self, path, params=None):
        """Call the GitHub API and return parsed JSON.

        Raises McpRepoError with a human-readable message on any failure,
        so the engine can surface it to the agent instead of crashing.
        """
        self.ensure_one()
        url = GH_API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        request.add_header("Authorization", "Bearer %s" % self.token.strip())
        try:
            with urllib.request.urlopen(request, timeout=GH_TIMEOUT) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as error:
            body = error.read().decode()[:300]
            _logger.warning("GitHub API %s on %s: %s", error.code, url, body)
            raise McpRepoError(
                _("GitHub API error %(code)s on %(path)s: %(body)s",
                  code=error.code, path=path, body=body)
            )
        except Exception as error:
            _logger.warning("GitHub request failed: %s", error)
            raise McpRepoError(_("GitHub request failed: %s", error))

    def default_branch(self):
        """Resolve the default branch, or the configured one."""
        self.ensure_one()
        if self.branch:
            return self.branch
        owner, repo = self._owner_repo()
        info = self._gh_request("/repos/%s/%s" % (owner, repo))
        return info.get("default_branch") or "main"

    # ------------------------------------------------------------------
    # Tool backends — called from the engine, already perm-checked
    # ------------------------------------------------------------------
    def gh_info(self):
        """repo_list entry: label, url, resolved branch, notes."""
        self.ensure_one()
        owner, repo = self._owner_repo()
        try:
            branch = self.default_branch()
        except McpRepoError as error:
            branch = _("unavailable: %s", error)
        return {
            "name": self.name,
            "url": "https://github.com/%s/%s" % (owner, repo),
            "branch": branch,
            "notes": self.notes or "",
        }

    def gh_tree(self, path, ref=None):
        """List one directory. Returns a list of entries."""
        self.ensure_one()
        owner, repo = self._owner_repo()
        params = {"ref": ref or self.default_branch()}
        entries = self._gh_request(
            "/repos/%s/%s/contents/%s" % (owner, repo, path.strip("/")),
            params=params,
        )
        if isinstance(entries, dict):
            # A file, not a directory — tell the caller what it is.
            return [{
                "name": entries.get("name"),
                "path": entries.get("path"),
                "type": entries.get("type"),
                "size": entries.get("size"),
            }]
        return [{
            "name": entry.get("name"),
            "path": entry.get("path"),
            "type": entry.get("type"),
            "size": entry.get("size"),
        } for entry in entries]

    def gh_read_file(self, path, ref=None):
        """Read a single file, capped at MAX_FILE_CHARS characters."""
        self.ensure_one()
        owner, repo = self._owner_repo()
        params = {"ref": ref or self.default_branch()}
        entry = self._gh_request(
            "/repos/%s/%s/contents/%s" % (owner, repo, path.strip("/")),
            params=params,
        )
        if isinstance(entry, list):
            raise McpRepoError(_("'%s' is a directory, not a file.", path))
        raw = base64.b64decode(entry.get("content") or b"")
        try:
            content = raw.decode("utf-8", errors="replace")
        except Exception:
            raise McpRepoError(_("'%s' is not a text file.", path))
        truncated = len(content) > MAX_FILE_CHARS
        return {
            "path": entry.get("path"),
            "size": entry.get("size"),
            "content": content[:MAX_FILE_CHARS],
            "truncated": truncated,
        }

    def gh_search(self, query, limit=20):
        """GitHub code search inside this repository."""
        self.ensure_one()
        owner, repo = self._owner_repo()
        full_query = "%s repo:%s/%s" % (query, owner, repo)
        result = self._gh_request(
            "/search/code",
            params={"q": full_query, "per_page": min(limit, 50)},
        )
        return [{
            "name": item.get("name"),
            "path": item.get("path"),
        } for item in result.get("items", [])]


class McpRepoError(Exception):
    """GitHub call failed — show the message to the agent."""
