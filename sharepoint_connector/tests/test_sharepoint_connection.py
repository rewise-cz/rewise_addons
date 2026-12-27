from unittest.mock import Mock

from odoo.tests import TransactionCase, tagged

from odoo.addons.sharepoint_connector.models.sharepoint_connection import SharePointGraphClient


@tagged("post_install", "-at_install")
class TestSharePointConnection(TransactionCase):
    def test_resolve_library_and_list_files(self):
        connection = self.env["sharepoint.connection"].create({
            "name": "Test SharePoint",
            "tenant_id": "tenant",
            "client_id": "client",
            "client_secret": "secret",
            "site_url": "https://example.sharepoint.com/sites/Accounting",
            "document_library": "Documents",
        })
        client = SharePointGraphClient(connection)
        site_response = Mock()
        site_response.json.return_value = {"id": "site-1"}
        drives_response = Mock()
        drives_response.json.return_value = {
            "value": [{"id": "drive-1", "name": "Documents"}],
        }
        files_response = Mock()
        files_response.json.return_value = {
            "value": [
                {"id": "file-1", "name": "statement.csv", "file": {}},
                {"id": "folder-1", "name": "Archive", "folder": {}},
            ],
        }
        client._request = Mock(side_effect=[site_response, drives_response, files_response])
        self.assertEqual(client._ensure_drive(), "drive-1")
        files = client.list_files("Serbia/11.2026/Statements")
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["id"], "file-1")
        site_url = client._request.call_args_list[0].args[1]
        self.assertIn("example.sharepoint.com:/sites/Accounting", site_url)
