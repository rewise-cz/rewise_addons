import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

BATCH_SIZE = 100
RETENTION_DAYS_PARAM = "rewise_mrp_import.retention_days"
SYNC_MODE_PARAM = "rewise_mrp_import.sync_mode"
DEFAULT_RETENTION_DAYS = 20
GC_BATCH_LIMIT = 1000


class MrpProductionImport(models.Model):
    _name = "mrp.production.import"
    _description = "Manufacturing Order Excel Import"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(
        string="Reference",
        readonly=True,
        copy=False,
        default="New",
    )
    year = fields.Integer(
        string="Year",
        required=True,
        default=lambda self: fields.Date.today().year,
    )
    month = fields.Selection(
        selection=[
            ("01", "January"), ("02", "February"), ("03", "March"),
            ("04", "April"), ("05", "May"), ("06", "June"),
            ("07", "July"), ("08", "August"), ("09", "September"),
            ("10", "October"), ("11", "November"), ("12", "December"),
        ],
        string="Month",
        required=True,
        default=lambda self: "%02d" % fields.Date.today().month,
    )
    file = fields.Binary(
        string="Excel File",
        attachment=True,
    )
    filename = fields.Char(
        string="Filename",
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("progress", "In Progress"),
            ("done", "Done"),
        ],
        string="Status",
        default="draft",
        readonly=True,
        tracking=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company,
    )
    line_ids = fields.One2many(
        comodel_name="mrp.production.import.line",
        inverse_name="import_id",
        string="Import Lines",
        readonly=True,
    )
    line_count = fields.Integer(
        string="Lines",
        compute="_compute_counts",
        compute_sudo=True,
    )
    done_count = fields.Integer(
        string="Done Lines",
        compute="_compute_counts",
        compute_sudo=True,
    )
    error_count = fields.Integer(
        string="Error Lines",
        compute="_compute_counts",
        compute_sudo=True,
    )
    skipped_count = fields.Integer(
        string="Skipped Lines",
        compute="_compute_counts",
        compute_sudo=True,
    )
    progress = fields.Float(
        string="Progress (%)",
        compute="_compute_counts",
        compute_sudo=True,
    )
    date_start = fields.Datetime(
        string="Processing Started",
        readonly=True,
    )
    date_end = fields.Datetime(
        string="Processing Finished",
        readonly=True,
    )

    @api.depends("line_ids.state")
    def _compute_counts(self) -> None:
        """
        Method: Compute line counters and the progress percentage.
        """
        for import_id in self:
            line_ids = import_id.line_ids
            total = len(line_ids)
            done_count = len(line_ids.filtered(lambda line_id: line_id.state == "done"))
            error_count = len(line_ids.filtered(lambda line_id: line_id.state == "error"))
            skipped_count = len(line_ids.filtered(lambda line_id: line_id.state == "skipped"))
            import_id.line_count = total
            import_id.done_count = done_count
            import_id.error_count = error_count
            import_id.skipped_count = skipped_count
            import_id.progress = (
                round(100.0 * (done_count + error_count + skipped_count) / total, 1)
                if total else 0.0
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = (
                    self.env["ir.sequence"].next_by_code("mrp.production.import") or "New"
                )
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Upload
    # ------------------------------------------------------------------

    def action_upload(self):
        """
        Method: Parse the file, create import lines and enqueue background batches.

        Duplicate detection happens here, synchronously, so duplicate lines are
        created directly as skipped and never reach the job queue.
        """
        for import_id in self:
            import_id._action_upload_single()
        return True

    def _action_upload_single(self) -> None:
        """
        Method: Upload flow for a single import record.

        Stored line messages are forced to ru_RU when the language is
        installed, so they stay Russian regardless of the user language.
        """
        self.ensure_one()
        if self.env["res.lang"].search_count([("code", "=", "ru_RU")]):
            self = self.with_context(lang="ru_RU")
        if self.state != "draft":
            raise UserError(_("The import has already been uploaded."))
        if not self.file:
            raise UserError(_("Attach the Excel file first."))
        parser_model = self.env["mrp.production.import.parser"]
        parser_model.check_file(self.file)
        rows = parser_model.parse(self.file, self.year, int(self.month))
        if not rows:
            raise UserError(_("No data rows were found in the file."))
        line_vals_list = self._prepare_line_vals_list(rows)
        self.env["mrp.production.import.line"].create(line_vals_list)
        self.write({
            "state": "progress",
            "date_start": fields.Datetime.now(),
            "date_end": False,
        })
        self._enqueue_pending_lines()

    def _prepare_line_vals_list(self, rows):
        """
        Method: Build import line values marking duplicates as skipped.

        A row is a duplicate when the same key (reference + date + sheet)
        already exists in a done line of any import or in any line of an
        import currently being processed. Rows in error do not block a retry:
        they can be imported again after the data is fixed. Inside the file
        itself, the first occurrence of a key is imported, the following
        ones are skipped.

        :param rows: list of dicts returned by the parser
        """
        self.ensure_one()
        existing_keys = self._search_existing_keys(rows)
        seen_keys = set()
        line_vals_list = []
        for row in rows:
            vals = {
                "import_id": self.id,
                "sheet_name": row["sheet_name"],
                "date": row["date"],
                "default_code": row["default_code"],
                "qty": row["qty"],
            }
            if row["error"]:
                vals.update({
                    "state": "error",
                    "error_text": row["error"],
                })
                line_vals_list.append(vals)
                continue
            key = (row["default_code"], row["date"], row["sheet_name"])
            if key in seen_keys:
                vals.update({
                    "state": "skipped",
                    "error_text": _("Duplicate in the file"),
                })
            elif key in existing_keys:
                vals.update({
                    "state": "skipped",
                    "error_text": _("Already imported"),
                })
            else:
                vals["state"] = "pending"
                seen_keys.add(key)
            line_vals_list.append(vals)
        return line_vals_list

    def _search_existing_keys(self, rows):
        """
        Method: Find keys (reference + date + sheet) already done or in progress.

        Done lines whose manufacturing order was deleted or cancelled do not
        block a re-import: their production link is gone (or they were reset
        to error by the mrp.production unlink/cancel hooks).
        """
        self.ensure_one()
        default_codes = list({row["default_code"] for row in rows})
        dates = list({row["date"] for row in rows})
        sheet_names = list({row["sheet_name"] for row in rows})
        line_model = self.env["mrp.production.import.line"]
        existing_line_ids = line_model.search([
            ("default_code", "in", default_codes),
            ("date", "in", dates),
            ("sheet_name", "in", sheet_names),
            "|",
            "&",
            ("state", "=", "done"),
            ("production_id", "!=", False),
            ("import_id.state", "=", "progress"),
        ])
        return {
            (line_id.default_code, line_id.date, line_id.sheet_name)
            for line_id in existing_line_ids
        }

    # ------------------------------------------------------------------
    # Background processing (queue_job)
    # ------------------------------------------------------------------

    @api.model
    def _is_sync_mode(self) -> bool:
        """
        Method: Check whether imports must run synchronously.

        Controlled by the system parameter "rewise_mrp_import.sync_mode":
        any of 1/true/yes/on disables queue_job and processes the batches
        directly in the current request. Used as a fallback on platforms
        where the job runner is unavailable.
        """
        value = self.env["ir.config_parameter"].sudo().get_param(
            SYNC_MODE_PARAM, default=""
        )
        return str(value).lower() in ("1", "true", "yes", "on")

    def _enqueue_pending_lines(self) -> None:
        """
        Method: Enqueue pending lines as queue_job batches of BATCH_SIZE lines.

        When the system parameter "rewise_mrp_import.sync_mode" is enabled
        the batches are executed synchronously instead, committing after
        each batch.
        """
        self.ensure_one()
        pending_ids = self.line_ids.filtered(
            lambda line_id: line_id.state == "pending"
        ).ids
        if self._is_sync_mode():
            _logger.info(
                "Import %s: running %s lines synchronously "
                "(system parameter %s is set).",
                self.name, len(pending_ids), SYNC_MODE_PARAM,
            )
            for offset in range(0, len(pending_ids), BATCH_SIZE):
                batch_ids = pending_ids[offset:offset + BATCH_SIZE]
                self._process_batch(batch_ids)
                self.env.cr.commit()
            if not pending_ids:
                self._finalize()
            return
        for offset in range(0, len(pending_ids), BATCH_SIZE):
            batch_ids = pending_ids[offset:offset + BATCH_SIZE]
            self.with_delay(
                description="%s: lines %s-%s" % (
                    self.name, offset + 1, offset + len(batch_ids),
                ),
            )._process_batch(batch_ids)
        if not pending_ids:
            self._finalize()

    def _process_batch(self, line_ids) -> None:
        """
        Method: Process one batch of import lines (called by queue_job).

        :param line_ids: list of mrp.production.import.line ids
        """
        self.ensure_one()
        if self.env["res.lang"].search_count([("code", "=", "ru_RU")]):
            self = self.with_context(lang="ru_RU")
        line_model = self.env["mrp.production.import.line"]
        for line_id in line_model.browse(line_ids):
            if line_id.state != "pending":
                continue
            try:
                line_id._process()
            except Exception as error:
                line_id.write({
                    "state": "error",
                    "error_text": str(error),
                })
        if not self.line_ids.filtered(lambda line_id: line_id.state == "pending"):
            self._finalize()

    def _finalize(self) -> None:
        """
        Method: Mark the import as done when no pending lines remain.
        """
        self.ensure_one()
        self.write({
            "state": "done",
            "date_end": fields.Datetime.now(),
        })
        self.message_post(
            body=_(
                "Import finished: %(total)s lines, %(done)s done, "
                "%(errors)s errors, %(skipped)s skipped."
            ) % {
                "total": self.line_count,
                "done": self.done_count,
                "errors": self.error_count,
                "skipped": self.skipped_count,
            },
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_view_lines(self):
        """
        Method: Open the import lines grouped by status.
        """
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Import Lines"),
            "res_model": "mrp.production.import.line",
            "view_mode": "list,form",
            "domain": [("import_id", "=", self.id)],
            "context": {"search_default_group_by_state": True},
        }

    # ------------------------------------------------------------------
    # History cleanup (system AutoVacuum cron)
    # ------------------------------------------------------------------

    @api.autovacuum
    def _gc_import_history(self):
        """
        Method: Delete done imports older than the retention period.

        The retention period in days is stored in the system parameter
        rewise_mrp_import.retention_days (default 20). Only the import cards
        and their log lines are removed; the created manufacturing orders
        are kept. Runs inside the system AutoVacuum cron, no extra cron needed.
        """
        days = int(self.env["ir.config_parameter"].sudo().get_param(
            RETENTION_DAYS_PARAM, DEFAULT_RETENTION_DAYS,
        ))
        limit_date = fields.Datetime.now() - timedelta(days=days)
        old_import_ids = self.search([
            ("create_date", "<", limit_date),
            ("state", "=", "done"),
        ], limit=GC_BATCH_LIMIT)
        if not old_import_ids:
            return 0, 0
        count = len(old_import_ids)
        old_import_ids.unlink()
        _logger.info(
            "rewise_mrp_import: vacuumed %s imports older than %s days",
            count, days,
        )
        remaining = self.search_count([
            ("create_date", "<", limit_date),
            ("state", "=", "done"),
        ])
        return count, remaining
