import logging
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse

import requests

from odoo import fields, models
from odoo.exceptions import UserError


_logger = logging.getLogger(__name__)


class SharePointGraphClient:
    """Client: Read SharePoint sites, drives and files through Microsoft Graph."""

    graph_url = "https://graph.microsoft.com/v1.0"

    def __init__(self, connection) -> None:
        self.connection = connection
        self.session = requests.Session()
        self.access_token: Optional[str] = None
        self.site_id: Optional[str] = None
        self.drive_id: Optional[str] = None

    def _get_token(self) -> str:
        """
        Method: Get an application access token from Microsoft Entra ID.
        """
        if self.access_token:
            return self.access_token
        connection = self.connection.sudo()
        token_url = (
            "https://login.microsoftonline.com/%s/oauth2/v2.0/token"
            % quote(connection.tenant_id.strip(), safe="")
        )
        response = self._request(
            "POST",
            token_url,
            authenticated=False,
            data={
                "client_id": connection.client_id,
                "client_secret": connection.client_secret,
                "scope": "https://graph.microsoft.com/.default",
                "grant_type": "client_credentials",
            },
        )
        token = response.json().get("access_token")
        if not token:
            raise UserError(connection.env._("Microsoft did not return an access token."))
        self.access_token = token
        return token

    def _request(self, method: str, url: str, authenticated: bool = True, **kwargs):
        """
        Method: Execute an HTTP request and convert transport errors to Odoo errors.
        """
        headers = kwargs.pop("headers", {})
        if authenticated:
            headers["Authorization"] = "Bearer %s" % self._get_token()
        try:
            response = self.session.request(
                method,
                url,
                headers=headers,
                timeout=kwargs.pop("timeout", 60),
                **kwargs,
            )
        except requests.RequestException as error:
            raise UserError(
                self.connection.env._("SharePoint request failed: %s") % str(error)
            ) from error
        if not response.ok:
            detail = response.text[:1000]
            try:
                detail = response.json().get("error", {}).get("message", detail)
            except ValueError:
                pass
            raise UserError(
                self.connection.env._("Microsoft Graph returned HTTP %s: %s")
                % (response.status_code, detail)
            )
        return response

    def _ensure_drive(self) -> str:
        """
        Method: Resolve the configured SharePoint site and document library.
        """
        if self.drive_id:
            return self.drive_id
        connection = self.connection.sudo()
        parsed_url = urlparse(connection.site_url)
        if parsed_url.scheme != "https" or not parsed_url.hostname or not parsed_url.path:
            raise UserError(
                connection.env._("Enter a full HTTPS SharePoint site URL, including the site path.")
            )
        site_path = parsed_url.path.rstrip("/")
        site_response = self._request(
            "GET",
            "%s/sites/%s:%s" % (
                self.graph_url,
                parsed_url.hostname,
                quote(site_path, safe="/"),
            ),
        )
        self.site_id = site_response.json()["id"]
        drives_response = self._request(
            "GET",
            "%s/sites/%s/drives" % (self.graph_url, self.site_id),
        )
        drives = drives_response.json().get("value", [])
        drive = next(
            (
                item for item in drives
                if (item.get("name") or "").casefold()
                == connection.document_library.strip().casefold()
            ),
            None,
        )
        if not drive:
            raise UserError(
                connection.env._("Document library '%s' was not found on the SharePoint site.")
                % connection.document_library
            )
        self.drive_id = drive["id"]
        return self.drive_id

    def test_connection(self) -> Dict[str, str]:
        """
        Method: Test authentication and return resolved site and drive names.
        """
        drive_id = self._ensure_drive()
        drive = self._request(
            "GET",
            "%s/drives/%s" % (self.graph_url, drive_id),
        ).json()
        return {
            "site_id": self.site_id or "",
            "drive_name": drive.get("name", ""),
        }

    def list_files(self, folder_path: str) -> List[Dict[str, Any]]:
        """
        Method: List files in a SharePoint folder without changing remote data.
        """
        drive_id = self._ensure_drive()
        normalized_path = (folder_path or "").strip("/")
        if normalized_path:
            url = "%s/drives/%s/root:/%s:/children" % (
                self.graph_url,
                drive_id,
                quote(normalized_path, safe="/"),
            )
        else:
            url = "%s/drives/%s/root/children" % (self.graph_url, drive_id)
        files = []
        while url:
            payload = self._request("GET", url).json()
            files.extend(item for item in payload.get("value", []) if "file" in item)
            url = payload.get("@odata.nextLink")
        return files

    def get_file(self, file_id: str) -> Dict[str, Any]:
        """
        Method: Read current metadata for a SharePoint file.
        """
        drive_id = self._ensure_drive()
        return self._request(
            "GET",
            "%s/drives/%s/items/%s" % (self.graph_url, drive_id, quote(file_id, safe="")),
        ).json()

    def download_file(self, file_id: str) -> bytes:
        """
        Method: Download a SharePoint file in read-only mode.
        """
        drive_id = self._ensure_drive()
        response = self._request(
            "GET",
            "%s/drives/%s/items/%s/content" % (
                self.graph_url,
                drive_id,
                quote(file_id, safe=""),
            ),
        )
        return response.content


class SharePointConnection(models.Model):
    _name = "sharepoint.connection"
    _description = "SharePoint Connection"
    _order = "name"

    name = fields.Char(
        string="Name",
        required=True,
    )
    tenant_id = fields.Char(
        string="Tenant ID",
        required=True,
        groups="base.group_system",
    )
    client_id = fields.Char(
        string="Client ID",
        required=True,
        groups="base.group_system",
    )
    client_secret = fields.Char(
        string="Client Secret",
        required=True,
        groups="base.group_system",
        copy=False,
    )
    site_url = fields.Char(
        string="Site URL",
        required=True,
    )
    document_library = fields.Char(
        string="Document Library",
        required=True,
    )
    connection_status = fields.Selection(
        selection=[
            ("unchecked", "Not Checked"),
            ("connected", "Connected"),
            ("error", "Error"),
        ],
        string="Status",
        default="unchecked",
        readonly=True,
        copy=False,
    )
    last_check = fields.Datetime(
        string="Last Check",
        readonly=True,
        copy=False,
    )
    last_error = fields.Text(
        string="Last Error",
        readonly=True,
        copy=False,
    )

    def _get_client(self) -> SharePointGraphClient:
        """
        Method: Create a new Microsoft Graph client for this connection.
        """
        self.ensure_one()
        return SharePointGraphClient(self)

    def action_test_connection(self):
        """
        Method: Test the configured connection and display its result.
        """
        self.ensure_one()
        try:
            result = self._get_client().test_connection()
        except UserError as error:
            error_text = str(error)
            self.write({
                "connection_status": "error",
                "last_check": fields.Datetime.now(),
                "last_error": error_text,
            })
            _logger.warning("SharePoint connection test failed: %s", error_text)
            return self._get_notification("Connection Failed", error_text, "danger")
        self.write({
            "connection_status": "connected",
            "last_check": fields.Datetime.now(),
            "last_error": False,
        })
        return self._get_notification(
            "Connected",
            self.env._("The site and document library '%s' are available.")
            % result["drive_name"],
            "success",
        )

    def _get_notification(self, title: str, message: str, notification_type: str):
        """
        Method: Return a standard Odoo notification action.
        """
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._(title),
                "message": message,
                "type": notification_type,
                "sticky": notification_type == "danger",
            },
        }
