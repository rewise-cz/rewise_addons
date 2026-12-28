import csv
import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List

from odoo.exceptions import UserError


PARSER_SELECTION = [
    ("auto", "Auto Detect"),
    ("unicredit_rs_pdf", "UniCredit Serbia (PDF)"),
    ("raiffeisen_cz_csv", "Raiffeisen Czech Republic (CSV)"),
]

PARSER_CODES = {code for code, unused_label in PARSER_SELECTION}


class BankStatementParser:
    """Service: Parse supported bank statement files into Odoo statement values."""

    def __init__(self, env) -> None:
        self.env = env

    def parse(self, parser_code: str, content: bytes, filename: str) -> Dict[str, Any]:
        """
        Method: Select a parser and return one normalized bank statement.
        """
        if parser_code not in PARSER_CODES:
            raise UserError(self.env._("Select a supported bank statement parser."))
        if parser_code == "auto":
            parser_code = self._detect_parser(content)
        if parser_code == "unicredit_rs_pdf":
            return self._parse_unicredit_pdf(content, filename)
        return self._parse_raiffeisen_csv(content, filename)

    def _detect_parser(self, content: bytes) -> str:
        """
        Method: Detect a supported parser from file content rather than its name.
        """
        if content.startswith(b"%PDF"):
            return "unicredit_rs_pdf"
        text = self._decode_csv(content)
        if "Datum provedení" in text and "Id transakce" in text:
            return "raiffeisen_cz_csv"
        raise UserError(self.env._("The file format was not recognized."))

    def _parse_unicredit_pdf(self, content: bytes, filename: str) -> Dict[str, Any]:
        """
        Method: Extract positioned text from a UniCredit PDF statement.
        """
        try:
            import pdfplumber
        except ImportError as error:
            raise UserError(
                self.env._("The Python package 'pdfplumber' is required to parse UniCredit PDF files.")
            ) from error
        try:
            with pdfplumber.open(io.BytesIO(content)) as document:
                text = "\n".join(
                    page.extract_text(x_tolerance=1, y_tolerance=3) or ""
                    for page in document.pages
                )
        except Exception as error:
            raise UserError(
                self.env._("The UniCredit PDF could not be read: %s") % str(error)
            ) from error
        return self._parse_unicredit_text(text, filename)

    def _parse_unicredit_text(self, text: str, filename: str) -> Dict[str, Any]:
        """
        Method: Parse extracted UniCredit text, balances and transaction blocks.
        """
        date_match = re.search(
            r"STANJE I PROMENE SREDSTAVA NA DAN\s+(\d{2}\.\d{2}\.\d{4})",
            text,
        )
        statement_match = re.search(r"Izvod broj\s+(\d+)", text, re.IGNORECASE)
        iban_match = re.search(r"(?m)^IBAN\s+([A-Z0-9]+)(?:\s+Z\.R\..*)?$", text)
        currency_match = re.search(
            r"stanje duguje potrazuje\s+([A-Z]{3})\s+zaduzenja",
            text,
            re.IGNORECASE,
        )
        balance_match = re.search(
            r"(?m)^(-?[\d.]+,\d{2})\s+(-?[\d.]+,\d{2})\s+"
            r"(-?[\d.]+,\d{2})\s+(-?[\d.]+,\d{2})\s+\d+\s+\d+",
            text,
        )
        if not all((date_match, statement_match, iban_match, balance_match, currency_match)):
            raise UserError(
                self.env._("UniCredit statement number, date, IBAN, currency or balances were not found.")
            )
        statement_date = datetime.strptime(date_match.group(1), "%d.%m.%Y").date()
        statement_number = statement_match.group(1)
        balance_start = self._parse_decimal(balance_match.group(1))
        balance_end = self._parse_decimal(balance_match.group(4))
        transactions = self._parse_unicredit_transactions(
            text,
            statement_number,
            statement_date,
        )
        if not transactions:
            raise UserError(self.env._("No transactions were found in the UniCredit statement."))
        transaction_total = sum(
            (Decimal(str(transaction["amount"])) for transaction in transactions),
            Decimal("0"),
        )
        expected_total = balance_end - balance_start
        if abs(transaction_total - expected_total) > Decimal("0.02"):
            raise UserError(
                self.env._(
                    "The UniCredit transaction total %s does not match the balance change %s."
                )
                % (transaction_total, expected_total)
            )
        return {
            "name": "IZVOD %s" % statement_number,
            "date": statement_date,
            "balance_start": float(balance_start),
            "balance_end_real": float(balance_end),
            "currency_code": currency_match.group(1).upper(),
            "account_number": iban_match.group(1).replace(" ", ""),
            "transactions": transactions,
        }

    def _parse_unicredit_transactions(
            self, text: str, statement_number: str, statement_date) -> List[Dict[str, Any]]:
        """
        Method: Split UniCredit text into numbered transaction blocks.
        """
        starts = list(re.finditer(r"(?m)^(\d{6})\s+", text))
        transactions = []
        for index, start_match in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
            block = text[start_match.start():end]
            transaction = self._parse_unicredit_transaction_block(
                block,
                start_match.group(1),
                statement_number,
                statement_date,
            )
            if transaction:
                transactions.append(transaction)
        return transactions

    def _parse_unicredit_transaction_block(
            self, block: str, sequence: str, statement_number: str, statement_date):
        """
        Method: Parse one numbered UniCredit transaction block.
        """
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            return None
        first_line = re.sub(r"^\d{6}\s+", "", lines[0])
        if re.fullmatch(r"Y\d+\s+1\s+0", first_line):
            return None
        amount_match = re.search(r"-?(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}", first_line)
        if not amount_match:
            raise UserError(
                self.env._("The amount of UniCredit transaction %s was not found.") % sequence
            )
        amount = self._parse_decimal(amount_match.group(0))
        prefix = first_line[:amount_match.start()].strip()
        suffix = first_line[amount_match.end():].strip()
        partner_name = re.sub(r"\s+\d{2}\.\d{2}\.\d{4}.*$", "", prefix).strip()
        if partner_name != "GWS":
            partner_name = re.sub(r"\s+GWS$", "", partner_name).strip()
        bank_references = re.findall(r"\b20\d{10,16}\b", block)
        bank_references += re.findall(r"\b\d{11,15}\b", suffix)
        references = list(dict.fromkeys(bank_references))
        purpose = re.sub(r"\b20\d{10,16}\b", "", suffix).strip()
        purpose = re.sub(r"^\d{3}\s+", "", purpose).strip()
        purpose = re.sub(r"\b\d{11,15}\b", "", purpose).strip(" -")
        if not purpose:
            purpose = self._get_unicredit_continuation_purpose(lines[1:]) or partner_name
        account_matches = re.findall(r"\b\d{3}-[0-9-]+-\d{1,4}\b", block)
        date_match = re.search(r"\b\d{2}\.\d{2}\.\d{4}\b", block)
        transaction_date = (
            datetime.strptime(date_match.group(0), "%d.%m.%Y").date()
            if date_match else statement_date
        )
        return {
            "date": transaction_date,
            "amount": float(amount),
            "payment_ref": purpose or first_line,
            "ref": " / ".join(references),
            "partner_name": partner_name,
            "account_number": account_matches[-1] if account_matches else "",
            "unique_import_id": "UNICREDIT-%s-%s" % (statement_number, sequence),
            "sequence": int(sequence),
        }

    def _get_unicredit_continuation_purpose(self, lines: List[str]) -> str:
        """
        Method: Find a payment purpose in continuation lines of a PDF transaction.
        """
        candidates = []
        for line in lines:
            if (
                re.search(r"\d{2}\.\d{2}\.\d{4}", line)
                or re.search(r"\d{3}-[0-9-]+-\d{1,4}", line)
                or line.startswith(("Izvod broj", "Rajiceva", "Tel ", "+IZV", "RSD "))
                or line.casefold().startswith(("ukupno ", "(ukupno "))
                or re.fullmatch(r"[\d\s-]+", line)
            ):
                continue
            candidates.append(line)
        return candidates[-1] if candidates else ""

    def _parse_raiffeisen_csv(self, content: bytes, filename: str) -> Dict[str, Any]:
        """
        Method: Parse a semicolon-delimited Raiffeisen movement CSV file.
        """
        text = self._decode_csv(content)
        reader = csv.DictReader(io.StringIO(text), delimiter=";")
        required_columns = {
            "Datum provedení",
            "Číslo účtu",
            "Číslo protiúčtu",
            "Název protiúčtu",
            "Zpráva",
            "Poznámka",
            "VS",
            "KS",
            "SS",
            "Zaúčtovaná částka",
            "Měna účtu",
            "Id transakce",
        }
        field_names = set(reader.fieldnames or [])
        missing_columns = required_columns - field_names
        if missing_columns:
            raise UserError(
                self.env._("Raiffeisen CSV columns are missing: %s")
                % ", ".join(sorted(missing_columns))
            )
        rows = list(reader)
        if not rows:
            raise UserError(self.env._("The Raiffeisen CSV file contains no transactions."))
        currencies = {row["Měna účtu"].strip().upper() for row in rows if row["Měna účtu"].strip()}
        if len(currencies) != 1:
            raise UserError(self.env._("One Raiffeisen CSV file must contain exactly one currency."))
        account_numbers = {row["Číslo účtu"].strip() for row in rows if row["Číslo účtu"].strip()}
        if len(account_numbers) != 1:
            raise UserError(self.env._("One Raiffeisen CSV file must contain exactly one bank account."))
        transactions = []
        for sequence, row in enumerate(rows, start=1):
            try:
                transaction_date = datetime.strptime(
                    row["Datum provedení"].strip(), "%d.%m.%Y"
                ).date()
                amount = self._parse_decimal(row["Zaúčtovaná částka"])
            except (ValueError, InvalidOperation) as error:
                raise UserError(
                    self.env._("Invalid date or amount in Raiffeisen CSV row %s.") % sequence
                ) from error
            payment_parts = [row["Zpráva"].strip(), row["Poznámka"].strip()]
            reference_parts = [
                "%s: %s" % (code, row[code].strip())
                for code in ("VS", "KS", "SS")
                if row[code].strip()
            ]
            transactions.append({
                "date": transaction_date,
                "amount": float(amount),
                "payment_ref": " / ".join(part for part in payment_parts if part),
                "ref": " / ".join(reference_parts),
                "partner_name": row["Název protiúčtu"].strip(),
                "account_number": row["Číslo protiúčtu"].strip(),
                "unique_import_id": row["Id transakce"].strip(),
                "sequence": sequence,
            })
        statement_date = max(transaction["date"] for transaction in transactions)
        return {
            "name": Path(filename).stem or "Raiffeisen %s" % statement_date,
            "date": statement_date,
            "currency_code": currencies.pop(),
            "account_number": account_numbers.pop(),
            "transactions": transactions,
        }

    def _decode_csv(self, content: bytes) -> str:
        """
        Method: Decode Raiffeisen CSV content with BOM or Central European encoding.
        """
        for encoding in ("utf-8-sig", "cp1250"):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise UserError(self.env._("The CSV encoding is not supported. Use UTF-8 with BOM or CP1250."))

    def _parse_decimal(self, value: str) -> Decimal:
        """
        Method: Parse European and plain decimal number representations.
        """
        normalized = (value or "").strip().replace(" ", "").replace("\u00a0", "")
        if "," in normalized:
            normalized = normalized.replace(".", "").replace(",", ".")
        try:
            return Decimal(normalized)
        except InvalidOperation as error:
            raise UserError(self.env._("Invalid numeric value '%s'.") % value) from error
