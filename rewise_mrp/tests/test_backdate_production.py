# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.stock_account.tests.common import TestStockValuationCommon


@tagged("post_install", "-at_install")
class TestBackdateProduction(TestStockValuationCommon):
    """
    Test: Manual production date backdating for manufacturing orders.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.finished_product = cls.env["product.product"].create({
            "name": "Finished Desk",
            "is_storable": True,
            "categ_id": cls.category_avco_auto.id,
        })
        cls.component_wood = cls.env["product.product"].create({
            "name": "Wood Panel",
            "is_storable": True,
            "categ_id": cls.category_avco_auto.id,
            "standard_price": 30.0,
        })
        cls.component_screw = cls.env["product.product"].create({
            "name": "Screw 4x40",
            "is_storable": True,
            "categ_id": cls.category_avco_auto.id,
            "standard_price": 0.5,
        })
        cls.bom = cls.env["mrp.bom"].create({
            "product_tmpl_id": cls.finished_product.product_tmpl_id.id,
            "product_qty": 1.0,
            "bom_line_ids": [
                Command.create({
                    "product_id": cls.component_wood.id,
                    "product_qty": 2.0,
                }),
                Command.create({
                    "product_id": cls.component_screw.id,
                    "product_qty": 4.0,
                }),
            ],
        })
        production_location_id = cls.env["stock.location"].search([
            ("usage", "=", "production"),
            ("company_id", "in", [cls.company.id, False]),
        ], limit=1)
        production_location_id.valuation_account_id = cls.account_stock_variation.id

    def _make_production(self, product_qty=1.0):
        """
        Method: Create and confirm a manufacturing order with components on hand.
        """
        self._make_in_move(self.component_wood, 10.0)
        self._make_in_move(self.component_screw, 20.0)
        production_id = self.env["mrp.production"].create({
            "product_id": self.finished_product.id,
            "product_qty": product_qty,
            "bom_id": self.bom.id,
            "picking_type_id": self.warehouse.manu_type_id.id,
            "location_src_id": self.stock_location.id,
            "location_dest_id": self.stock_location.id,
        })
        production_id.action_confirm()
        production_id.qty_producing = product_qty
        for move_raw_id in production_id.move_raw_ids:
            move_raw_id.quantity = move_raw_id.product_uom_qty
            move_raw_id.picked = True
        return production_id

    def _mark_done(self, production_id) -> None:
        """
        Method: Finish a manufacturing order, answering the backorder wizard if it appears.
        """
        result = production_id.button_mark_done()
        if isinstance(result, dict) and result.get("res_model") == "mrp.production.backorder":
            wizard_id = self.env["mrp.production.backorder"].browse(result["res_id"])
            wizard_id.action_backorder()
        self.assertEqual(production_id.state, "done")

    def test_backdate_full_chain(self):
        """
        Test: Manual date is applied to the order, stock moves, move lines, journal entries and quants.
        """
        backdate = fields.Datetime.now() - timedelta(days=10)
        production_id = self._make_production()
        production_id.write({
            "is_manual_date": True,
            "actual_production_date": backdate,
        })
        self._mark_done(production_id)

        self.assertEqual(production_id.date_start, backdate)
        self.assertEqual(production_id.date_finished, backdate)

        move_ids = production_id.move_raw_ids | production_id.move_finished_ids
        for stock_move_id in move_ids:
            self.assertEqual(stock_move_id.date, backdate)
            for move_line_id in stock_move_id.move_line_ids:
                self.assertEqual(move_line_id.date, backdate)
            if stock_move_id.account_move_id:
                self.assertEqual(stock_move_id.account_move_id.date, backdate.date())

        self.assertTrue(
            move_ids.account_move_id,
            "Journal entries must be created for automated valuation",
        )

        quant_id = self.env["stock.quant"].search([
            ("product_id", "=", self.finished_product.id),
            ("location_id", "=", self.stock_location.id),
        ], limit=1)
        self.assertTrue(quant_id)
        self.assertEqual(quant_id.in_date, backdate)

    def test_default_flow_not_affected(self):
        """
        Test: Without the manual date option the standard Odoo flow posts with the current date.
        """
        today = fields.Date.today()
        production_id = self._make_production()
        self.assertFalse(production_id.is_manual_date)
        self._mark_done(production_id)

        self.assertEqual(fields.Date.to_date(production_id.date_finished), today)
        move_ids = production_id.move_raw_ids | production_id.move_finished_ids
        for stock_move_id in move_ids:
            self.assertEqual(fields.Date.to_date(stock_move_id.date), today)
            if stock_move_id.account_move_id:
                self.assertEqual(stock_move_id.account_move_id.date, today)

    def test_manual_date_required(self):
        """
        Test: Finishing an order with the manual date option enabled but empty date is blocked.
        """
        production_id = self._make_production()
        production_id.is_manual_date = True
        with self.assertRaises(UserError):
            production_id.button_mark_done()

    def test_disabled_option_ignores_date(self):
        """
        Test: A filled date is ignored when the manual date option is disabled again.
        """
        today = fields.Date.today()
        production_id = self._make_production()
        production_id.write({
            "is_manual_date": True,
            "actual_production_date": fields.Datetime.now() - timedelta(days=10),
        })
        production_id.is_manual_date = False
        self._mark_done(production_id)

        self.assertEqual(fields.Date.to_date(production_id.date_finished), today)
