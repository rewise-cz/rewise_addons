{
    "name": "Rewise MRP: Excel Import",
    "summary": "Import manufacturing orders from the Excel production log",
    "description": """
Import manufacturing orders from the Excel production log ("Форма учёта").

Each sheet of the file is a production site (work center), each row is a
product with its internal reference, each day column holds the produced
quantity. The import creates draft manufacturing orders with the manual
production date preset (rewise_mrp), so the user only has to confirm and
finish them with the correct backdate.

Processing runs in background through queue_job batches of 100 lines.
Duplicate cells (product + day + sheet already imported or in progress)
are skipped synchronously at upload time and never reach the job queue.
Import cards and their lines are vacuumed after a configurable retention
period (system parameter rewise_mrp_import.retention_days, default 20).
""",
    "version": "19.0.1.0.0",
    "category": "Manufacturing/Manufacturing",
    "author": "Rewise",
    "website": "",
    "license": "LGPL-3",
    "depends": [
        "mrp",
        "stock",
        "rewise_mrp",
        "queue_job",
    ],
    "external_dependencies": {
        "python": ["openpyxl"],
    },
    "data": [
        "security/ir.model.access.csv",
        "data/ir_sequence_data.xml",
        "data/ir_config_parameter_data.xml",
        "views/mrp_production_views.xml",
        "views/mrp_production_import_views.xml",
        "views/mrp_production_import_menus.xml",
    ],
    "installable": True,
    "application": False,
}
