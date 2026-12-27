import fnmatch
import logging
from datetime import date
from typing import Any, Dict, List, Optional

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .bank_statement_parser import PARSER_SELECTION, BankStatementParser


_logger = logging.getLogger(__name__)

RUSSIAN_MONTHS = (
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)


class BankImportRule(models.Model):
    _name = "bank.import.rule"
    _description = "Bank Statement Import Rule"
    _order = "company_id, name"
    _check_company_auto = True

    name = fields.Char(
        string="Name",
        required=True,
    )
    active = fields.Boolean(
        default=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    sharepoint_connection_id = fields.Many2one(
        comodel_name="sharepoint.connection",
        string="SharePoint Connection",
        required=True,
    )
    document_type = fields.Selection(
        selection=[("bank_statement", "Bank Statement")],
        string="Document Type",
        required=True,
        default="bank_statement",
    )
    root_folder = fields.Char(
        string="Root Folder",
        required=True,
    )
    month_folder_format = fields.Selection(
        selection=[
            ("russian_month", "Russian Month and Year"),
            ("numeric_month", "MM.YYYY"),
            ("custom", "Custom Format"),
        ],
        string="Month Folder Format",
        required=True,
        default="russian_month",
    )
    custom_month_format = fields.Char(
        string="Custom Month Format",
        default="{month} {year}",
        help="Available placeholders: {month}, {month_number}, {year}.",
    )
    subfolder = fields.Char(
        string="Statements Subfolder",
        required=True,
    )
    filename_filter = fields.Char(
        string="Filename Filter",
        default="*",
        help="Optional shell-style pattern, for example *.csv.",
    )
    parser_template = fields.Selection(
        selection=PARSER_SELECTION,
        string="Parser Template",
        required=True,
        default="auto",
    )
    journal_id = fields.Many2one(
        comodel_name="account.journal",
        string="Bank Journal",
        required=True,
        domain="[('type', '=', 'bank'), ('company_id', '=', company_id)]",
        check_company=True,
    )
    is_daily_enabled = fields.Boolean(
        string="Include in Daily Import",
        default=True,
    )
    months_back = fields.Integer(
        string="Previous Months to Scan",
        default=1,
        help="Zero scans only the current month; one scans the current and previous months.",
    )
    specific_month = fields.Date(
        string="Specific Month for Manual Run",
        help="If set, only this month is processed by Collect Now. The schedule ignores it.",
    )
    example_path = fields.Char(
        string="Example Path",
        compute="_compute_example_path",
    )
    file_log_ids = fields.One2many(
        comodel_name="bank.import.file.log",
        inverse_name="rule_id",
        string="Imported Files",
    )
    last_run = fields.Datetime(
        string="Last Run",
        readonly=True,
        copy=False,
    )
    last_result = fields.Char(
        string="Last Result",
        readonly=True,
        copy=False,
    )

    @api.constrains("months_back")
    def _check_months_back(self) -> None:
        """
        Method: Limit the number of months scanned in one rule run.
        """
        for import_rule_id in self:
            if import_rule_id.months_back < 0 or import_rule_id.months_back > 24:
                raise ValidationError(
                    self.env._("Previous months to scan must be between 0 and 24.")
                )

    @api.constrains("company_id", "journal_id")
    def _check_journal_company(self) -> None:
        """
        Method: Ensure that the target bank journal belongs to the rule company.
        """
        for import_rule_id in self:
            if import_rule_id.journal_id.company_id != import_rule_id.company_id:
                raise ValidationError(
                    self.env._("The bank journal must belong to the company selected in the rule.")
                )

    @api.depends(
        "sharepoint_connection_id.document_library",
        "root_folder",
        "month_folder_format",
        "custom_month_format",
        "subfolder",
    )
    def _compute_example_path(self) -> None:
        """
        Method: Build a live example of the current-month SharePoint path.
        """
        today = fields.Date.today()
        for import_rule_id in self:
            library = import_rule_id.sharepoint_connection_id.document_library or ""
            folder = import_rule_id._build_folder_path(today)
            import_rule_id.example_path = " / ".join(
                part for part in (library, folder) if part
            )

    def _get_month_folder_name(self, month_date: date) -> str:
        """
        Method: Format a month folder according to the rule settings.
        """
        self.ensure_one()
        month_date = fields.Date.to_date(month_date)
        month_name = RUSSIAN_MONTHS[month_date.month - 1]
        if self.month_folder_format == "numeric_month":
            return "%02d.%04d" % (month_date.month, month_date.year)
        if self.month_folder_format == "custom":
            try:
                return self.custom_month_format.format(
                    month=month_name,
                    month_number="%02d" % month_date.month,
                    year=month_date.year,
                )
            except (AttributeError, KeyError, ValueError) as error:
                raise UserError(
                    self.env._("The custom month folder format is invalid: %s") % str(error)
                ) from error
        return "%s %04d" % (month_name, month_date.year)

    def _build_folder_path(self, month_date: date) -> str:
        """
        Method: Build a normalized SharePoint folder path for one month.
        """
        self.ensure_one()
        month_folder = self._get_month_folder_name(month_date)
        return "/".join(
            part.strip("/")
            for part in (self.root_folder, month_folder, self.subfolder)
            if part and part.strip("/")
        )

    def _get_months(self, manual: bool) -> List[date]:
        """
        Method: Return first-day dates for all months included in one run.
        """
        self.ensure_one()
        if manual and self.specific_month:
            specific_month = fields.Date.to_date(self.specific_month)
            return [date(specific_month.year, specific_month.month, 1)]
        today = fields.Date.today()
        current_month = date(today.year, today.month, 1)
        months = []
        for offset in range(self.months_back + 1):
            month_index = current_month.month - 1 - offset
            year = current_month.year + month_index // 12
            month = month_index % 12 + 1
            months.append(date(year, month, 1))
        return months

    def action_test_path(self):
        """
        Method: Check the current-month folder and return its file count.
        """
        self.ensure_one()
        folder_path = self._build_folder_path(fields.Date.today())
        try:
            files = self.sharepoint_connection_id._get_client().list_files(folder_path)
        except UserError as error:
            return self._get_notification("Folder Check Failed", str(error), "danger")
        first_file = files[0].get("name", "") if files else ""
        message = self.env._("Folder found. Files: %s.", len(files))
        if first_file:
            message += " " + self.env._("First file: %s.", first_file)
        return self._get_notification("Folder Found", message, "success")

    def action_collect_now(self):
        """
        Method: Run this rule immediately outside the schedule.
        """
        self.ensure_one()
        result = self._collect_rules(self, manual=True)
        message = self.env._(
            "Loaded: %(loaded)s. Skipped: %(skipped)s. Errors: %(errors)s.",
            loaded=result["loaded"],
            skipped=result["skipped"],
            errors=result["errors"],
        )
        notification_type = "danger" if result["errors"] else "success"
        return self._get_notification("Import Finished", message, notification_type)

    def _collect_rules(self, import_rules, manual: bool = False) -> Dict[str, int]:
        """
        Method: Collect all selected files for a recordset of rules.
        """
        result = {"loaded": 0, "skipped": 0, "errors": 0}
        for import_rule_id in import_rules:
            company = import_rule_id.company_id
            import_rule_id = import_rule_id.with_context(
                allowed_company_ids=[company.id]
            ).with_company(company)
            rule_result = import_rule_id._collect_one_rule(manual=manual)
            for key in result:
                result[key] += rule_result[key]
        return result

    def _collect_one_rule(self, manual: bool) -> Dict[str, int]:
        """
        Method: Collect one rule while isolating folder and file errors.
        """
        self.ensure_one()
        result = {"loaded": 0, "skipped": 0, "errors": 0}
        client = self.sharepoint_connection_id._get_client()
        for month_date in self._get_months(manual=manual):
            folder_path = self._build_folder_path(month_date)
            try:
                files = client.list_files(folder_path)
            except Exception as error:
                _logger.exception("Bank import folder failed: %s", folder_path)
                self._create_file_log(
                    file_name="(folder)",
                    file_path=folder_path,
                    status="error",
                    message=str(error),
                    source="automatic",
                    sharepoint_file_id="folder:%s" % folder_path,
                    sharepoint_etag=month_date.isoformat(),
                )
                result["errors"] += 1
                continue
            for file_metadata in sorted(files, key=lambda item: item.get("name", "")):
                if not self._matches_filename(file_metadata.get("name", "")):
                    continue
                duplicate = self._find_remote_duplicate(file_metadata)
                if duplicate:
                    result["skipped"] += 1
                    continue
                file_path = "%s/%s" % (folder_path, file_metadata.get("name", ""))
                try:
                    content = client.download_file(file_metadata["id"])
                except Exception as error:
                    _logger.exception("SharePoint file download failed: %s", file_path)
                    self._create_file_log(
                        file_name=file_metadata.get("name", ""),
                        file_path=file_path,
                        status="error",
                        message=str(error),
                        source="automatic",
                        sharepoint_file_id=file_metadata.get("id", ""),
                        sharepoint_etag=self._get_file_version(file_metadata),
                    )
                    result["errors"] += 1
                    continue
                file_result = self._process_remote_file(
                    file_metadata,
                    file_path,
                    content,
                )
                result[file_result] += 1
        self.write({
            "last_run": fields.Datetime.now(),
            "last_result": self.env._(
                "Loaded: %(loaded)s. Skipped: %(skipped)s. Errors: %(errors)s.",
                loaded=result["loaded"],
                skipped=result["skipped"],
                errors=result["errors"],
            ),
        })
        return result

    def _matches_filename(self, file_name: str) -> bool:
        """
        Method: Apply the optional case-insensitive filename pattern.
        """
        self.ensure_one()
        pattern = (self.filename_filter or "*").strip()
        return fnmatch.fnmatchcase(file_name.casefold(), pattern.casefold())

    def _get_file_version(self, file_metadata: Dict[str, Any]) -> str:
        """
        Method: Read the SharePoint file version used for duplicate protection.
        """
        return (
            file_metadata.get("eTag")
            or file_metadata.get("etag")
            or file_metadata.get("lastModifiedDateTime")
            or ""
        )

    def _find_remote_duplicate(self, file_metadata: Dict[str, Any]):
        """
        Method: Find an earlier log entry with the same SharePoint ID and version.
        """
        self.ensure_one()
        return self.env["bank.import.file.log"].search([
            ("rule_id", "=", self.id),
            ("sharepoint_file_id", "=", file_metadata.get("id", "")),
            ("sharepoint_etag", "=", self._get_file_version(file_metadata)),
        ], limit=1)

    def _process_remote_file(
            self, file_metadata: Dict[str, Any], file_path: str, content: bytes) -> str:
        """
        Method: Parse and import one remote file, then record its outcome.
        """
        self.ensure_one()
        file_name = file_metadata.get("name", "")
        try:
            statement, ignored_quantity = self._create_statement_from_content(
                self.journal_id,
                self.parser_template,
                content,
                file_name,
            )
        except Exception as error:
            _logger.exception("Bank statement import failed: %s", file_path)
            self._create_file_log(
                file_name=file_name,
                file_path=file_path,
                status="error",
                message=str(error),
                source="automatic",
                sharepoint_file_id=file_metadata.get("id", ""),
                sharepoint_etag=self._get_file_version(file_metadata),
            )
            return "errors"
        if not statement:
            self._create_file_log(
                file_name=file_name,
                file_path=file_path,
                status="skipped",
                message=self.env._("All transactions were already imported."),
                source="automatic",
                sharepoint_file_id=file_metadata.get("id", ""),
                sharepoint_etag=self._get_file_version(file_metadata),
            )
            return "skipped"
        message = self.env._("Created statement %s.", statement.name)
        if ignored_quantity:
            message += " " + self.env._(
                "Ignored duplicate or zero transactions: %s.", ignored_quantity
            )
        self._create_file_log(
            file_name=file_name,
            file_path=file_path,
            status="loaded",
            message=message,
            source="automatic",
            sharepoint_file_id=file_metadata.get("id", ""),
            sharepoint_etag=self._get_file_version(file_metadata),
            statement_id=statement.id,
        )
        return "loaded"

    def _create_statement_from_content(
            self, journal, parser_template: str, content: bytes, file_name: str):
        """
        Method: Use the standard Odoo statement import pipeline for parsed values.
        """
        parser = BankStatementParser(self.env)
        statement_values = parser.parse(parser_template, content, file_name)
        statement_values["reference"] = file_name
        account_number = statement_values.pop("account_number", "")
        currency_code = statement_values.pop("currency_code", None)
        statements_values = [statement_values]
        journal._check_parsed_data(statements_values, account_number)
        checked_journal = journal._find_additional_data(
            currency_code,
            account_number,
        )
        statements_values = checked_journal._complete_bank_statement_vals(
            statements_values,
            checked_journal,
            account_number,
            attachment=None,
        )
        statement_ids, ignored_quantity = checked_journal._create_bank_statements(
            statements_values,
            raise_no_imported_file=False,
        )
        return self.env["account.bank.statement"].browse(statement_ids), ignored_quantity

    def _create_file_log(self, **values):
        """
        Method: Create a file log with the rule, journal and company already filled.
        """
        self.ensure_one()
        values.setdefault("rule_id", self.id)
        values.setdefault("journal_id", self.journal_id.id)
        values.setdefault("company_id", self.company_id.id)
        return self.env["bank.import.file.log"].create(values)

    @api.model
    def _run_scheduled_import(self) -> Dict[str, int]:
        """
        Method: Run all enabled daily rules across all companies.
        """
        import_rules = self.sudo().search([
            ("active", "=", True),
            ("is_daily_enabled", "=", True),
        ])
        return self._collect_rules(import_rules, manual=False)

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
