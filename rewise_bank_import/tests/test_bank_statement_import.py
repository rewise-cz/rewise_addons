import base64
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged

from odoo.addons.rewise_bank_import.models.bank_statement_parser import BankStatementParser


@tagged("post_install", "-at_install")
class TestBankStatementImport(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parser = BankStatementParser(cls.env)
        cls.journal = cls.company_data["default_journal_bank"].copy({
            "name": "Test Imported Bank",
            "bank_account_id": False,
        })
        cls.csv_content = cls._get_csv_content()

    @classmethod
    def _get_csv_content(cls):
        currency = cls.company_data["company"].currency_id.name
        rows = [
            [
                "Datum provedení", "Číslo účtu", "Číslo protiúčtu",
                "Název protiúčtu", "Zpráva", "Poznámka", "VS", "KS", "SS",
                "Zaúčtovaná částka", "Měna účtu", "Id transakce",
            ],
            [
                "10.11.2026", "CZ123", "9876543210", cls.partner_a.name,
                "Invoice payment", "November", "12345", "0308", "",
                "1.250,50", currency, "RB-TRANSACTION-1",
            ],
            [
                "11.11.2026", "CZ123", "", "Bank", "Fee", "", "", "", "",
                "-25,50", currency, "RB-TRANSACTION-2",
            ],
        ]
        return ("\r\n".join(";".join(row) for row in rows)).encode("utf-8-sig")

    def test_unicredit_pdf_text(self):
        fixture_path = Path(__file__).parent / "fixtures" / "unicredit_rs.txt"
        parsed = self.parser._parse_unicredit_text(
            fixture_path.read_text(encoding="utf-8"),
            "unicredit_109.pdf",
        )
        self.assertEqual(parsed["name"], "IZVOD 109")
        self.assertEqual(parsed["currency_code"], "RSD")
        self.assertEqual(parsed["account_number"], "RS35170003006255600092")
        self.assertEqual(len(parsed["transactions"]), 37)
        self.assertAlmostEqual(parsed["balance_start"], 1434275.68)
        self.assertAlmostEqual(parsed["balance_end_real"], 459345.75)
        self.assertTrue(all(
            transaction["unique_import_id"].startswith("UNICREDIT-109-")
            for transaction in parsed["transactions"]
        ))
        self.assertEqual(parsed["transactions"][-1]["payment_ref"], "Interni nalog")

    def test_raiffeisen_csv_and_auto_detect(self):
        parsed = self.parser.parse("auto", self.csv_content, "raiffeisen.csv")
        self.assertEqual(parsed["currency_code"], self.env.company.currency_id.name)
        self.assertEqual(parsed["account_number"], "CZ123")
        self.assertEqual(len(parsed["transactions"]), 2)
        self.assertEqual(parsed["transactions"][0]["amount"], 1250.50)
        self.assertEqual(parsed["transactions"][0]["partner_name"], self.partner_a.name)
        self.assertIn("VS: 12345", parsed["transactions"][0]["ref"])
        self.assertEqual(parsed["transactions"][1]["unique_import_id"], "RB-TRANSACTION-2")

    def test_standard_statement_pipeline_and_duplicates(self):
        partner_bank = self.env["res.partner.bank"].create({
            "partner_id": self.partner_a.id,
            "acc_number": "9876543210",
        })
        statement, ignored_quantity = self.env["bank.import.rule"]._create_statement_from_content(
            self.journal,
            "auto",
            self.csv_content,
            "raiffeisen.csv",
        )
        self.assertEqual(len(statement), 1)
        self.assertEqual(ignored_quantity, 0)
        self.assertEqual(len(statement.line_ids), 2)
        first_line = statement.line_ids.filtered(
            lambda line: line.unique_import_id.endswith("RB-TRANSACTION-1")
        )
        self.assertEqual(first_line.partner_id, self.partner_a)
        self.assertEqual(first_line.partner_bank_id, partner_bank)
        self.assertEqual(self.journal.bank_account_id.acc_number, "CZ123")

        duplicate_statement, ignored_quantity = self.env["bank.import.rule"]._create_statement_from_content(
            self.journal,
            "raiffeisen_cz_csv",
            self.csv_content,
            "raiffeisen.csv",
        )
        self.assertFalse(duplicate_statement)
        self.assertEqual(ignored_quantity, 2)
        self.assertEqual(self.env["account.bank.statement.line"].search_count([
            ("unique_import_id", "=ilike", "%RB-TRANSACTION-1"),
        ]), 1)

    def test_manual_wizard_and_file_log(self):
        wizard = self.env["bank.manual.import.wizard"].create({
            "journal_id": self.journal.id,
            "parser_template": "auto",
            "upload_file": base64.b64encode(self.csv_content),
            "file_name": "manual_raiffeisen.csv",
        })
        action = wizard.action_import()
        self.assertEqual(action["type"], "ir.actions.client")
        self.assertEqual(action["params"]["next"]["type"], "ir.actions.act_window_close")
        log = self.env["bank.import.file.log"].search([
            ("journal_id", "=", self.journal.id),
            ("source", "=", "manual"),
        ], order="id desc", limit=1)
        statement = log.statement_id
        self.assertEqual(len(statement.line_ids), 2)
        self.assertEqual(log.status, "loaded")
        self.assertFalse(log.rule_id)

        second_wizard = wizard.copy()
        duplicate_action = second_wizard.action_import()
        self.assertEqual(duplicate_action["type"], "ir.actions.client")
        latest_log = self.env["bank.import.file.log"].search([
            ("journal_id", "=", self.journal.id),
            ("source", "=", "manual"),
        ], order="id desc", limit=1)
        self.assertEqual(latest_log.status, "skipped")
        self.assertEqual(self.env["account.bank.statement"].search_count([
            ("journal_id", "=", self.journal.id),
        ]), 1)

    def test_sharepoint_rule_collect_and_path(self):
        connection = self.env["sharepoint.connection"].create({
            "name": "Test SharePoint",
            "tenant_id": "tenant",
            "client_id": "client",
            "client_secret": "secret",
            "site_url": "https://example.sharepoint.com/sites/Accounting",
            "document_library": "Documents",
        })
        import_rule = self.env["bank.import.rule"].create({
            "name": "Czech Raiffeisen",
            "company_id": self.env.company.id,
            "sharepoint_connection_id": connection.id,
            "root_folder": "Czech",
            "month_folder_format": "numeric_month",
            "subfolder": "Statements",
            "filename_filter": "*.csv",
            "parser_template": "raiffeisen_cz_csv",
            "journal_id": self.journal.id,
            "specific_month": date(2026, 11, 15),
        })
        self.assertEqual(import_rule._build_folder_path(date(2026, 11, 1)), "Czech/11.2026/Statements")
        import_rule.month_folder_format = "russian_month"
        self.assertEqual(import_rule._get_month_folder_name(date(2026, 11, 1)), "Ноябрь 2026")
        import_rule.month_folder_format = "numeric_month"

        client = Mock()
        client.list_files.return_value = [{
            "id": "sharepoint-file-1",
            "name": "raiffeisen.csv",
            "eTag": "version-1",
            "file": {},
        }]
        client.download_file.return_value = self.csv_content
        with patch.object(type(connection), "_get_client", return_value=client):
            action = import_rule.action_collect_now()
            self.assertEqual(action["params"]["type"], "success")
            client.list_files.assert_called_once_with("Czech/11.2026/Statements")
            log = self.env["bank.import.file.log"].search([
                ("rule_id", "=", import_rule.id),
            ])
            self.assertEqual(len(log), 1)
            self.assertEqual(log.status, "loaded")
            self.assertEqual(len(log.statement_id.line_ids), 2)

            second_action = import_rule.action_collect_now()
            self.assertEqual(second_action["params"]["type"], "success")
            self.assertIn("Skipped: 1", second_action["params"]["message"])
            self.assertEqual(self.env["bank.import.file.log"].search_count([
                ("rule_id", "=", import_rule.id),
            ]), 1)
        self.assertTrue(import_rule.last_run)
