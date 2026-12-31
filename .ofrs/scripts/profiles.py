"""Curated Oracle SQL patterns. The registry accepts no arbitrary SQL fragments."""

import json
import re
from pathlib import Path

import sqlglot
from review import review_sql
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[1]
META = json.loads((ROOT / "knowledge/objects.json").read_text())
# Subject, SELECT expressions, FROM, scope bind, temporal expression, grain, notes
RECIPES = {
    "ap-lines": (
        "Payables invoice lines",
        "h.INVOICE_ID h.INVOICE_NUM h.INVOICE_DATE l.LINE_NUMBER l.LINE_TYPE_LOOKUP_CODE h.INVOICE_CURRENCY_CODE l.AMOUNT",
        (
            "AP_INVOICES_ALL h",
            ("AP_INVOICE_LINES_ALL l", "l.INVOICE_ID", "h.INVOICE_ID", False),
        ),
        "h.ORG_ID P_BU_ID",
        "h.INVOICE_DATE",
        "INVOICE_ID LINE_NUMBER",
        "Includes all line types. Do not sum header amounts at line grain. Reconcile cancellations separately.",
    ),
    "ar-lines": (
        "Receivables transaction lines",
        "h.CUSTOMER_TRX_ID h.TRX_NUMBER h.TRX_DATE l.CUSTOMER_TRX_LINE_ID l.LINE_TYPE h.INVOICE_CURRENCY_CODE l.EXTENDED_AMOUNT",
        (
            "RA_CUSTOMER_TRX_ALL h",
            (
                "RA_CUSTOMER_TRX_LINES_ALL l",
                "l.CUSTOMER_TRX_ID",
                "h.CUSTOMER_TRX_ID",
                False,
            ),
        ),
        "h.ORG_ID P_BU_ID",
        "h.TRX_DATE",
        "CUSTOMER_TRX_LINE_ID",
        "Separate merchandise, freight and tax types before financial reconciliation.",
    ),
    "po-lines": (
        "Purchasing document lines",
        "h.PO_HEADER_ID h.SEGMENT1:DOCUMENT_NUMBER h.TYPE_LOOKUP_CODE l.PO_LINE_ID l.LINE_NUM l.ITEM_ID l.QUANTITY l.UNIT_PRICE h.CURRENCY_CODE",
        (
            "PO_HEADERS_ALL h",
            ("PO_LINES_ALL l", "l.PO_HEADER_ID", "h.PO_HEADER_ID", False),
        ),
        "h.PRC_BU_ID P_BU_ID",
        "h.CREATION_DATE",
        "PO_LINE_ID",
        "Creation date uses the header. Quantity times unit price is not a universal amount for services.",
    ),
    "gl-journal": (
        "Journal lines",
        "h.LEDGER_ID h.JE_HEADER_ID l.JE_LINE_NUM l.EFFECTIVE_DATE h.STATUS h.CURRENCY_CODE l.CODE_COMBINATION_ID c.CHART_OF_ACCOUNTS_ID l.ENTERED_DR l.ENTERED_CR l.ACCOUNTED_DR l.ACCOUNTED_CR",
        (
            "GL_JE_HEADERS h",
            ("GL_JE_LINES l", "l.JE_HEADER_ID", "h.JE_HEADER_ID", False),
            (
                "GL_CODE_COMBINATIONS c",
                "c.CODE_COMBINATION_ID",
                "l.CODE_COMBINATION_ID",
                True,
            ),
        ),
        "h.LEDGER_ID P_LEDGER_ID",
        "l.EFFECTIVE_DATE",
        "JE_HEADER_ID JE_LINE_NUM",
        "Keep entered amounts by currency and accounted amounts by ledger. All statuses included. Reconcile posted balanced journals individually.",
    ),
    "fa-book": (
        "Asset book snapshot",
        "b.ASSET_ID a.ASSET_NUMBER b.BOOK_TYPE_CODE b.DATE_EFFECTIVE b.DATE_INEFFECTIVE b.COST",
        ("FA_BOOKS b", ("FA_ADDITIONS_B a", "a.ASSET_ID", "b.ASSET_ID", False)),
        "b.BOOK_TYPE_CODE P_BOOK",
        "book",
        "ASSET_ID BOOK_TYPE_CODE",
        "Book row active at the exact as-of instant. End is exclusive. Book history does not establish retirement status.",
    ),
    "ce-lines": (
        "Bank statement lines",
        "h.STATEMENT_HEADER_ID h.STATEMENT_NUMBER l.STATEMENT_LINE_ID l.BOOKING_DATE l.AMOUNT",
        (
            "CE_STATEMENT_HEADERS h",
            (
                "CE_STATEMENT_LINES l",
                "l.STATEMENT_HEADER_ID",
                "h.STATEMENT_HEADER_ID",
                False,
            ),
        ),
        "h.BANK_ACCOUNT_ID P_BANK_ACCOUNT_ID",
        "l.BOOKING_DATE",
        "STATEMENT_LINE_ID",
        "Booking date controls inclusion. Confirm currency and debit or credit sign conventions before summing amounts.",
    ),
    "projects": (
        "Project register",
        "p.PROJECT_ID p.SEGMENT1:PROJECT_NUMBER p.ORG_ID p.START_DATE p.COMPLETION_DATE",
        ("PJF_PROJECTS_ALL_B p",),
        "p.ORG_ID P_ORG_ID",
        "p.START_DATE",
        "PROJECT_ID",
        "Projects starting in range. Confirm the project organization context and inclusion of undated projects.",
    ),
    "scm-material": (
        "Inventory transactions",
        "t.TRANSACTION_ID t.ORGANIZATION_ID t.INVENTORY_ITEM_ID t.TRANSACTION_DATE t.TRANSACTION_QUANTITY t.TRANSACTION_UOM",
        ("INV_MATERIAL_TXNS t",),
        "t.ORGANIZATION_ID P_INVENTORY_ORG_ID",
        "t.TRANSACTION_DATE",
        "TRANSACTION_ID",
        "Preserve signed quantities and separate items, units and inventory organizations.",
    ),
    "hcm-assignment": (
        "Assignment snapshot",
        "a.ASSIGNMENT_ID a.BUSINESS_GROUP_ID a.ASSIGNMENT_TYPE a.ORGANIZATION_ID a.EFFECTIVE_START_DATE a.EFFECTIVE_END_DATE a.EFFECTIVE_SEQUENCE",
        ("PER_ALL_ASSIGNMENTS_M a",),
        "a.BUSINESS_GROUP_ID P_BUSINESS_GROUP_ID",
        "assignment",
        "ASSIGNMENT_ID",
        "Includes all assignment types and statuses. Business group is not person-level security. Require approved HCM row access before execution.",
    ),
}


def plan(name, config=None):
    config = config or {}
    title, projection, tables, scope, when, key, note = RECIPES[name]
    field, bind = scope.split()
    params = {bind: "VARCHAR2" if bind == "P_BOOK" else "NUMBER"}
    clauses = [field + " = :" + bind]
    if when == "book":
        params["P_AS_OF"] = "DATE with time"
        clauses += [
            "b.DATE_EFFECTIVE <= :P_AS_OF",
            "(b.DATE_INEFFECTIVE IS NULL OR b.DATE_INEFFECTIVE > :P_AS_OF)",
        ]
    elif when == "assignment":
        params["P_AS_OF"] = "DATE midnight"
        clauses += [
            ":P_AS_OF BETWEEN a.EFFECTIVE_START_DATE AND a.EFFECTIVE_END_DATE",
            "a.EFFECTIVE_LATEST_CHANGE = 'Y'",
        ]
    else:
        params.update(P_FROM="DATE midnight inclusive", P_TO="DATE midnight inclusive")
        clauses += [when + " >= :P_FROM", when + " < :P_TO + 1"]
    flex = config.get("flexfield")
    if flex:
        supported = {"gl-journal": "c.SEGMENT1", "ap-lines": "h.ATTRIBUTE1"}
        if name not in supported or not re.fullmatch(
            "[A-Z][A-Z0-9_]{0,29}", flex["alias"]
        ):
            raise ValueError("Unsupported flexfield or alias")
        projection += " " + supported[name] + ":" + flex["alias"]
        if name == "gl-journal":
            clauses.append("c.CHART_OF_ACCOUNTS_ID = :P_COA_ID")
            params["P_COA_ID"] = "NUMBER"
        else:
            clauses.append("h.ATTRIBUTE_CATEGORY = :P_CONTEXT")
            params["P_CONTEXT"] = "VARCHAR2"
    cols = []
    values = []
    for item in projection.split():
        expression, _, alias = item.partition(":")
        label = alias or expression.split(".")[-1]
        if label in cols:
            raise ValueError("Duplicate projection")
        values.append(expression + " AS " + label)
        cols.append(label)
    style = config.get("join_style", "legacy")
    if style not in ("legacy", "ansi"):
        raise ValueError("Expected legacy or ansi join style")
    source = " FROM " + tables[0]
    predicates = []
    # The first key belongs to the incoming table, including the optional side.
    for table, incoming, parent, optional in tables[1:]:
        if flex and name == "gl-journal":
            optional = False  # A chart of accounts filter requires a match.
        if style == "ansi":
            kind = "LEFT JOIN" if optional else "JOIN"
            source += f"\n  {kind} {table} ON {incoming} = {parent}"
        else:
            source += ",\n       " + table
            mark = "(+)" if optional else ""
            predicates.append(f"{incoming}{mark} = {parent}")
    clauses = predicates + clauses
    access = config.get("access")
    if access:
        if name == "hcm-assignment":
            raise ValueError("A generic scope filter cannot authorize HCM assignments")
        if not all(
            re.fullmatch("[A-Z][A-Z0-9_]{0,29}", access[k]) for k in ("view", "column")
        ):
            raise ValueError("Invalid entitlement identifier")
        clauses.append(
            "EXISTS (SELECT 1 FROM "
            + access["view"]
            + " auth WHERE auth."
            + access["column"]
            + " = "
            + field
            + ")"
        )
    core = (
        "SELECT "
        + ",\n       ".join(values)
        + "\n "
        + source
        + "\n WHERE "
        + "\n   AND ".join(clauses)
    )
    sql = core + "\n ORDER BY " + ", ".join(key.split())
    tree = sqlglot.parse_one(sql, read="oracle")
    objects = {
        t.alias_or_name.lower(): t.name
        for t in tree.find_all(exp.Table)
        if t.alias_or_name.lower() != "auth"
    }
    for col in tree.find_all(exp.Column):
        if not col.table or col.table == "auth":
            continue
        if col.name not in META[objects[col.table]]["columns"]:
            raise ValueError("Column outside metadata contract")
    keys = ", ".join(key.split())
    control = (
        "WITH detail AS (\n"
        + core
        + "\n)\nSELECT "
        + keys
        + ", COUNT(*) AS OCCURRENCES\n  FROM detail\n GROUP BY "
        + keys
        + "\nHAVING COUNT(*) > 1"
    )
    review_sql(control)
    return {
        "title": title,
        "sql": sql,
        "control": control,
        "columns": cols,
        "grain": key.split(),
        "parameters": params,
        "sources": {t: META[t]["source"] for t in objects.values()},
        "note": note,
        "scope": field,
        "row_access": "User-specified entitlement view, unverified"
        if access
        else "No entitlement view supplied. Scope bind alone is insufficient.",
        "status": "Tenant validation required",
    }


def write_plan(out, p):
    (out / "dataset.sql").write_text(p["sql"])
    (out / "controls.sql").write_text(p["control"])
    for file, data in [
        ("parameters", p["parameters"]),
        ("sql-review", review_sql(p["sql"])),
        ("contract", {k: v for k, v in p.items() if k not in ("sql", "control")}),
    ]:
        (out / (file + ".json")).write_text(json.dumps(data, indent=2))
