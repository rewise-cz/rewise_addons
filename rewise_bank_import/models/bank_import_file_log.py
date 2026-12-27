from odoo import api, fields, models
from odoo.exceptions import UserError


class BankImportFileLog(models.Model):
    _name = "bank.import.file.log"
    _description = "Bank Statement Imported File Log"
    _order = "processed_at desc, id desc"
    _check_company_auto = True

    file_name = fields.Char(
        string="File Name",
        required=True,
        readonly=True,
    )
    file_path = fields.Char(
        string="File Path",
        readonly=True,
    )
    sharepoint_file_id = fields.Char(
        string="SharePoint File ID",
        readonly=True,
        index=True,
    )
    sharepoint_etag = fields.Char(
        string="SharePoint Version (eTag)",
        readonly=True,
        index=True,
    )
    content_hash = fields.Char(
        string="Manual File SHA-256",
        readonly=True,
        index=True,
    )
    rule_id = fields.Many2one(
        comodel_name="bank.import.rule",
        string="Import Rule",
        readonly=True,
        ondelete="set null",
        index=True,
    )
    journal_id = fields.Many2one(
        comodel_name="account.journal",
        string="Bank Journal",
        required=True,
        readonly=True,
        check_company=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company,
        index=True,
    )
    processed_at = fields.Datetime(
        string="Processed At",
        default=fields.Datetime.now,
        required=True,
        readonly=True,
    )
    status = fields.Selection(
        selection=[
            ("loaded", "Loaded"),
            ("skipped", "Skipped"),
            ("error", "Error"),
        ],
        string="Status",
        required=True,
        readonly=True,
        index=True,
    )
    source = fields.Selection(
        selection=[
            ("automatic", "SharePoint"),
            ("manual", "Manual Upload"),
        ],
        string="Source",
        required=True,
        default="automatic",
        readonly=True,
    )
    message = fields.Text(
        string="Message",
        readonly=True,
    )
    statement_id = fields.Many2one(
        comodel_name="account.bank.statement",
        string="Created Statement",
        readonly=True,
    )
    is_retry_possible = fields.Boolean(
        string="Retry Possible",
        compute="_compute_is_retry_possible",
    )

    @api.depends("status", "source", "rule_id", "sharepoint_file_id")
    def _compute_is_retry_possible(self) -> None:
        """
        Method: Determine whether a failed remote file can be downloaded again.
        """
        for file_log_id in self:
            file_log_id.is_retry_possible = bool(
                file_log_id.status == "error"
                and file_log_id.source == "automatic"
                and file_log_id.rule_id
                and file_log_id.sharepoint_file_id
                and not file_log_id.sharepoint_file_id.startswith("folder:")
            )

    def action_retry(self):
        """
        Method: Download and process a failed SharePoint file again.
        """
        self.ensure_one()
        if not self.is_retry_possible:
            raise UserError(self.env._("This file cannot be retried from its log entry."))
        client = self.rule_id.sharepoint_connection_id._get_client()
        file_metadata = client.get_file(self.sharepoint_file_id)
        content = client.download_file(self.sharepoint_file_id)
        result = self.rule_id._process_remote_file(
            file_metadata,
            self.file_path,
            content,
        )
        if result == "errors":
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Retry Failed"),
                    "message": self.env._("The file still could not be imported. Check the latest log entry."),
                    "type": "danger",
                    "sticky": True,
                },
            }
        latest_log = self.env["bank.import.file.log"].search([
            ("rule_id", "=", self.rule_id.id),
            ("sharepoint_file_id", "=", self.sharepoint_file_id),
            ("id", "!=", self.id),
        ], order="id desc", limit=1)
        if latest_log.statement_id:
            return {
                "type": "ir.actions.act_window",
                "res_model": "account.bank.statement",
                "res_id": latest_log.statement_id.id,
                "view_mode": "form",
                "target": "current",
            }
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("File Processed"),
                "message": latest_log.message,
                "type": "success",
            },
        }
