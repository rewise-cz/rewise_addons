import base64
import math
from datetime import date

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestRewiseManagementExports(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        plan_model = cls.env['account.analytic.plan']

        def get_or_create_plan(name):
            plan = plan_model.search([
                ('name', '=ilike', name),
                ('parent_id', '=', False),
            ], limit=1)
            return plan or plan_model.create({'name': name})

        cls.department_plan = get_or_create_plan('Departments')
        cls.cost_plan = get_or_create_plan('Cost Items')
        analytic_model = cls.env['account.analytic.account']
        cls.department_parent = analytic_model.create({
            'name': 'Rewise Test',
            'plan_id': cls.department_plan.id,
        })
        cls.department = analytic_model.create({
            'name': 'Retail Packaging Test',
            'plan_id': cls.department_plan.id,
            'parent_id': cls.department_parent.id,
        })
        cls.department_second = analytic_model.create({
            'name': 'Management Company Test',
            'plan_id': cls.department_plan.id,
        })
        cls.cost_item = analytic_model.create({
            'name': 'Accounting Test',
            'plan_id': cls.cost_plan.id,
        })

    def _create_invoice(
            self, move_type, distribution=None, account=None,
            quantity=2, product=None, sale_line=None):
        default_account = (
            self.company_data['default_account_expense']
            if move_type in ('in_invoice', 'in_refund')
            else self.company_data['default_account_revenue']
        )
        invoice = self.env['account.move'].create({
            'move_type': move_type,
            'partner_id': self.partner_a.id,
            'invoice_date': fields.Date.from_string('2026-09-15'),
            'date': fields.Date.from_string('2026-09-15'),
            'invoice_line_ids': [Command.create({
                'name': 'Test line',
                'product_id': (product or self.product_a).id,
                'quantity': quantity,
                'price_unit': 100,
                'account_id': (account or default_account).id,
                'tax_ids': [Command.clear()],
                'analytic_distribution': distribution or {},
                'sale_line_ids': [Command.set(sale_line.ids)] if sale_line else [],
            })],
        })
        invoice.action_post()
        return invoice

    def test_external_ids_are_preserved_generated_and_immutable(self):
        partner = self.env['res.partner'].create({
            'name': '1C Partner',
            'external_id': '1C-PARTNER-001',
        })
        self.assertEqual(partner.external_id, '1C-PARTNER-001')
        generated_partner = self.env['res.partner'].create({'name': 'New Partner'})
        self.assertTrue(generated_partner.external_id)
        self.assertNotEqual(generated_partner.external_id, partner.external_id)
        with self.assertRaises(ValidationError):
            partner.write({'external_id': 'CHANGED'})

        product = self.env['product.template'].create({
            'name': '1C Product',
            'external_id': '1C-PRODUCT-001',
        })
        self.assertEqual(product.external_id, '1C-PRODUCT-001')
        with self.assertRaises(ValidationError):
            product.write({'external_id': 'CHANGED'})

    def test_analytic_parent_cycle_is_forbidden(self):
        with self.assertRaises(ValidationError):
            self.department_parent.write({'parent_id': self.department.id})

    def test_sales_export_analytic_split_and_xlsx(self):
        income_other = self.company_data['default_account_revenue'].copy({
            'name': 'Other Sales Income Test',
            'account_type': 'income_other',
        })
        invoice = self._create_invoice(
            'out_invoice',
            {
                str(self.department.id): 70,
                str(self.department_second.id): 30,
            },
            account=income_other,
        )
        line = invoice.invoice_line_ids
        wizard = self.env['rewise.management.export.wizard'].create({
            'export_type': 'sales',
            'date_from': '2026-09-01',
            'date_to': '2026-09-30',
        })
        rows = [row for row in wizard._get_sales_rows() if row['_line_id'] == line.id]
        self.assertEqual(len(rows), 2)
        self.assertTrue(math.isclose(math.fsum(row['revenue'] for row in rows), 200.0))
        self.assertTrue(math.isclose(math.fsum(row['quantity'] for row in rows), 2.0))
        self.assertEqual(rows[0]['period'], date(2026, 9, 1))
        by_department = {row['department1']: row for row in rows}
        self.assertEqual(by_department['Retail Packaging Test']['department2'], 'Rewise Test')
        self.assertEqual(by_department['Retail Packaging Test']['revenue'], 140.0)
        self.assertEqual(by_department['Management Company Test']['revenue'], 60.0)
        self.assertEqual(
            by_department['Retail Packaging Test']['partner_code'],
            self.partner_a.external_id,
        )
        self.assertEqual(
            by_department['Retail Packaging Test']['product_code'],
            self.product_a.product_tmpl_id.external_id,
        )

        # Other income on a sales invoice must not be duplicated in fixed costs.
        cost_wizard = self.env['rewise.management.export.wizard'].create({
            'export_type': 'fixed_costs',
            'date_from': '2026-09-01',
            'date_to': '2026-09-30',
        })
        self.assertFalse([
            row for row in cost_wizard._get_cost_rows() if row['_line_id'] == line.id
        ])

        action = wizard.action_export()
        wizard.invalidate_recordset(['export_data'])
        self.assertTrue(base64.b64decode(wizard.export_data).startswith(b'PK'))
        self.assertTrue(wizard.export_filename.startswith('rewise_sales_'))
        self.assertEqual(action['type'], 'ir.actions.act_url')

    def test_cost_export_and_required_analytics(self):
        distribution = {f'{self.department.id},{self.cost_item.id}': 100}
        bill = self._create_invoice('in_invoice', distribution=distribution)
        line = bill.invoice_line_ids
        wizard = self.env['rewise.management.export.wizard'].create({
            'export_type': 'fixed_costs',
            'date_from': '2026-09-01',
            'date_to': '2026-09-30',
        })
        rows = [row for row in wizard._get_cost_rows() if row['_line_id'] == line.id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['amount'], 200.0)
        self.assertEqual(rows[0]['department1'], 'Retail Packaging Test')
        self.assertEqual(rows[0]['cost_item'], 'Accounting Test')
        self.assertEqual(rows[0]['profit_item'], 'Accounting Test')
        self.assertEqual(rows[0]['document_type'], 'Vendor Bill')

        with self.assertRaises(ValidationError):
            self._create_invoice('in_invoice')

        plain_line = self._create_invoice('out_invoice').invoice_line_ids
        fallback = wizard._analytic_allocations(plain_line)
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]['percent'], 100.0)
        self.assertFalse(fallback[0]['department'])
        self.assertFalse(fallback[0]['cost_item'])

    def test_partial_invoices_allocate_stock_cost_once(self):
        product = self.env['product.product'].create({
            'name': 'Partial Invoice Product Test',
            'type': 'consu',
            'is_storable': True,
            'standard_price': 40.0,
            'list_price': 100.0,
        })
        warehouse = self.env['stock.warehouse'].search([
            ('company_id', '=', self.company_data['company'].id),
        ], limit=1)
        self.assertTrue(warehouse)
        customer_location = self.env.ref('stock.stock_location_customers')
        order = self.env['sale.order'].sudo().create({
            'partner_id': self.partner_a.id,
            'company_id': self.company_data['company'].id,
            'date_order': '2026-09-15 10:00:00',
            'order_line': [Command.create({
                'product_id': product.id,
                'product_uom_qty': 2,
                'product_uom_id': product.uom_id.id,
                'price_unit': 100,
            })],
        })
        sale_line = order.order_line
        stock_move = self.env['stock.move'].sudo().create({
            'product_id': product.id,
            'product_uom_qty': 2,
            'product_uom': product.uom_id.id,
            'location_id': warehouse.lot_stock_id.id,
            'location_dest_id': customer_location.id,
            'sale_line_id': sale_line.id,
            'state': 'done',
            'move_line_ids': [Command.create({
                'product_id': product.id,
                'product_uom_id': product.uom_id.id,
                'quantity': 2,
                'location_id': warehouse.lot_stock_id.id,
                'location_dest_id': customer_location.id,
                'state': 'done',
            })],
        })
        stock_move.value_manual = 80.0

        invoices = [
            self._create_invoice(
                'out_invoice', quantity=1, product=product, sale_line=sale_line,
            )
            for unused in range(2)
        ]
        wizard = self.env['rewise.management.export.wizard'].create({
            'export_type': 'sales',
            'date_from': '2026-09-01',
            'date_to': '2026-09-30',
        })
        rows = wizard._get_sales_rows()
        invoice_lines = invoices[0].invoice_line_ids | invoices[1].invoice_line_ids
        test_rows = [row for row in rows if row['_line_id'] in invoice_lines.ids]
        self.assertEqual(len(test_rows), 2)
        for line in invoice_lines:
            line_rows = [row for row in test_rows if row['_line_id'] == line.id]
            self.assertEqual(math.fsum(row['cost'] for row in line_rows), 40.0)
        self.assertEqual(math.fsum(row['cost'] for row in test_rows), 80.0)

    def test_period_validation(self):
        with self.assertRaises(UserError):
            self.env['rewise.management.export.wizard'].create({
                'export_type': 'sales',
                'date_from': '2026-10-01',
                'date_to': '2026-09-30',
            })
