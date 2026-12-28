import base64
import hashlib

from odoo import api, fields, models

from ..models.bank_statement_parser import PARSER_SELECTION


class BankManualImportWizard(models.TransientModel):
    _name = "bank.manual.import.wizard"
    _description = "Manual Bank Statement Import"

    journal_id = fields.Many2one(
        comodel_name="account.journal",
        string="Bank Journal",
        required=True,
        domain="[('type', '=', 'bank')]",
    )
    parser_template = fields.Selection(
        selection=PARSER_SELECTION,
        string="Parser Template",
        required=True,
        default="auto",
    )
    upload_file = fields.Binary(
        string="Statement File",
        required=True,
        attachment=False,
    )
    file_name = fields.Char(
        string="File Name",
        required=True,
    )

    @api.model
    def default_get(self, fields_list):
        """
        Method: Prefill the journal and parser from the bank journal card.
        """
        values = super().default_get(fields_list)
        journal_id = values.get("journal_id") or self.env.context.get("active_id")
        if self.env.context.get("active_model") == "account.journal" and journal_id:
            journal = self.env["account.journal"].browse(journal_id)
            values["journal_id"] = journal.id
            values["parser_template"] = journal.bank_import_parser_template
        return values

    def action_import(self):
        """
        Method: Import an uploaded statement and create a manual file log.
        """
        self.ensure_one()
        content = base64.b64decode(self.upload_file)
        content_hash = hashlib.sha256(content).hexdigest()
        duplicate = self.env["bank.import.file.log"].search([
            ("source", "=", "manual"),
            ("journal_id", "=", self.journal_id.id),
            ("content_hash", "=", content_hash),
            ("status", "in", ["loaded", "skipped"]),
        ], limit=1)
        if duplicate:
            self._create_log(
                content_hash=content_hash,
                status="skipped",
                message=self.env._("The same manual file was already imported."),
                statement_id=duplicate.statement_id.id,
            )
            return self._get_notification(
                "Duplicate File",
                self.env._("The same manual file was already imported."),
                "warning",
            )
        journal = self.journal_id.with_context(
            allowed_company_ids=[self.journal_id.company_id.id]
        ).with_company(self.journal_id.company_id)
        try:
            statement, ignored_quantity = self.env["bank.import.rule"]._create_statement_from_content(
                journal,
                self.parser_template,
                content,
                self.file_name,
            )
        except Exception as error:
            self._create_log(
                content_hash=content_hash,
                status="error",
                message=str(error),
            )
            return self._get_notification("Import Failed", str(error), "danger")
        if not statement:
            self._create_log(
                content_hash=content_hash,
                status="skipped",
                message=self.env._("All transactions were already imported."),
            )
            return self._get_notification(
                "Nothing Imported",
                self.env._("All transactions were already imported."),
                "warning",
            )
        message = self.env._("Created statement %s.", statement.name)
        if ignored_quantity:
            message += " " + self.env._(
                "Ignored duplicate or zero transactions: %s.", ignored_quantity
            )
        self._create_log(
            content_hash=content_hash,
            status="loaded",
            message=message,
            statement_id=statement.id,
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Import Finished"),
                "message": message,
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _create_log(self, content_hash: str, status: str, message: str, statement_id=None):
        """
        Method: Create metadata for a manual import without storing the source file.
        """
        self.ensure_one()
        return self.env["bank.import.file.log"].create({
            "file_name": self.file_name,
            "file_path": self.env._("Manual upload"),
            "sharepoint_file_id": "manual:%s" % content_hash,
            "sharepoint_etag": content_hash,
            "content_hash": content_hash,
            "journal_id": self.journal_id.id,
            "company_id": self.journal_id.company_id.id,
            "source": "manual",
            "status": status,
            "message": message,
            "statement_id": statement_id,
        })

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
