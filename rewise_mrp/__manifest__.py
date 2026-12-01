{
    "name": "Rewise MRP: Backdated Production",
    "summary": "Post manufacturing orders and all related documents with a manual production date",
    "description": """
Allow posting a manufacturing order with a manual (past) production date.

When "Set Date Manually" is enabled on a manufacturing order, finishing the
order posts the whole chain with the actual production date:
the manufacturing order dates, stock moves, move lines, quant incoming dates
and the generated journal entries. When the option is disabled, the standard
Odoo flow applies.
""",
    "version": "19.0.1.0.0",
    "category": "Manufacturing/Manufacturing",
    "author": "Rewise",
    "website": "",
    "license": "LGPL-3",
    "depends": [
        "mrp",
        "stock_account",
    ],
    "data": [
        "views/mrp_production_views.xml",
    ],
    "installable": True,
    "application": False,
}
