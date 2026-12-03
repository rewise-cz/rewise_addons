import base64
from datetime import date
from io import BytesIO

from openpyxl import load_workbook

from odoo import _, api, models
from odoo.exceptions import UserError

# Sheets with totals are not production sites and are skipped.
SKIP_SHEET_NAME = "итоги"
# Fixed layout of the production log template.
HEADER_ROW = 5
DAY_ROW = 3
FIRST_DATA_ROW = 6
ARTICLE_COLUMN = 7  # column G
QTY_HEADER_PREFIX = "кол-во"


class MrpProductionImportParser(models.AbstractModel):
    _name = "mrp.production.import.parser"
    _description = "Production Log Excel Parser"

    @api.model
    def parse(self, file_content, year, month):
        """
        Method: Parse the production log Excel file into import line values.

        Returns a list of dicts with keys: sheet_name, date, default_code,
        qty, error. Empty day cells produce no rows at all; cells with an
        invalid quantity produce a row with the error key filled.

        :param file_content: base64-encoded xlsx file (Binary field value)
        :param year: import year, e.g. 2026
        :param month: import month as int, 1..12
        """
        workbook = load_workbook(
            BytesIO(base64.b64decode(file_content)),
            read_only=True,
            data_only=True,
        )
        rows = []
        for sheet_name in workbook.sheetnames:
            if sheet_name.strip().lower() == SKIP_SHEET_NAME:
                continue
            rows.extend(self._parse_sheet(workbook[sheet_name], sheet_name, year, month))
        return rows

    def _parse_sheet(self, sheet, sheet_name, year, month):
        """
        Method: Parse a single sheet: products in rows, days in columns.
        """
        day_columns = self._find_day_columns(sheet)
        if not day_columns:
            return []
        rows = []
        for row in sheet.iter_rows(min_row=FIRST_DATA_ROW, values_only=True):
            default_code = self._clean_text(row[ARTICLE_COLUMN - 1])
            if not default_code:
                continue
            for column_index, day in day_columns:
                cell_value = row[column_index - 1] if column_index - 1 < len(row) else None
                if cell_value is None or cell_value == "":
                    # empty day cell: no production that day, nothing to import
                    continue
                qty, error = self._parse_qty(cell_value)
                rows.append({
                    "sheet_name": sheet_name,
                    "date": date(year, month, day),
                    "default_code": default_code,
                    "qty": qty,
                    "error": error,
                })
        return rows

    def _find_day_columns(self, sheet):
        """
        Method: Find day quantity columns by the header row.

        Day quantity columns are the ones whose header (row 5) starts with
        "кол-во"; the day number is taken from row 3 of the same column.
        This is more reliable than scanning row 3 for numbers, because the
        template stores formulas with numeric cached values in other columns.
        """
        header_cells = next(sheet.iter_rows(min_row=HEADER_ROW, max_row=HEADER_ROW, values_only=True))
        day_cells = next(sheet.iter_rows(min_row=DAY_ROW, max_row=DAY_ROW, values_only=True))
        day_columns = []
        for index, header_value in enumerate(header_cells, start=1):
            header_text = self._clean_text(header_value)
            if not header_text or not header_text.lower().startswith(QTY_HEADER_PREFIX):
                continue
            day_value = day_cells[index - 1] if index - 1 < len(day_cells) else None
            day = self._parse_day(day_value)
            if day:
                day_columns.append((index, day))
        return day_columns

    @staticmethod
    def _clean_text(value):
        """
        Function: Normalize a cell value into a stripped string or False.
        """
        if value is None:
            return False
        text = str(value).strip()
        return text or False

    @staticmethod
    def _parse_day(value):
        """
        Function: Parse the day number from the day row cell, False if invalid.
        """
        if isinstance(value, (int, float)) and float(value).is_integer():
            day = int(value)
            if 1 <= day <= 31:
                return day
        return False

    def _parse_qty(self, value):
        """
        Function: Parse the quantity cell, returns (qty, error).
        """
        try:
            qty = float(value)
        except (TypeError, ValueError):
            return 0.0, _("Invalid quantity")
        if qty <= 0:
            return 0.0, _("Invalid quantity")
        return qty, False

    @api.model
    def check_file(self, file_content):
        """
        Method: Validate that the uploaded file is a readable xlsx.
        """
        try:
            load_workbook(BytesIO(base64.b64decode(file_content)), read_only=True)
        except Exception as error:
            raise UserError(
                _("The uploaded file could not be read as an Excel (.xlsx) file: %s") % error
            )
