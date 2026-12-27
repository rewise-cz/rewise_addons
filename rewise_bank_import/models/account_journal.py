from odoo import fields, models

from .bank_statement_parser import PARSER_SELECTION


class AccountJournal(models.Model):
    _inherit = "account.journal"

    bank_import_parser_template = fields.Selection(
        selection=PARSER_SELECTION,
        string="Statement Parser Template",
        help="Parser used by the custom bank statement upload button.",
    )

    def action_rewise_manual_import(self):
        """
        Method: Open the custom manual bank statement import wizard.
        """
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Upload Bank Statement"),
            "res_model": "bank.manual.import.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_journal_id": self.id,
                "default_parser_template": self.bank_import_parser_template,
            },
        }
