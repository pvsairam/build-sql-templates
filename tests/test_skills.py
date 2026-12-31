"""Run with python -m unittest discover -s tests -v."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import xlrd
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".ofrs/scripts"))
from build import PROFILES, build, query
from profiles import RECIPES, plan
from review import review_rtf, review_sql, review_xls
from settings import read

EX = ROOT / "examples"
LIB = os.getenv("OFRS_JLIB")


class Skills(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def test_join_styles(self):
        from build import requested_join_style

        for text in ("ANSI", "new-style joins", "modern joins"):
            self.assertEqual(requested_join_style(text), "ansi")
        for text in ("old style", "no ANSI joins", "traditional joins"):
            self.assertEqual(requested_join_style(text), "legacy")
        for name in RECIPES:
            legacy = plan(name)
            ansi = plan(name, {"join_style": "ansi"})
            for key in ("sql", "control"):
                self.assertNotIn(" JOIN ", legacy[key])
                self.assertNotIn(
                    "Possible Cartesian product", review_sql(legacy[key])["review"]
                )
                if len(RECIPES[name][2]) > 1:
                    self.assertIn(" JOIN ", ansi[key])
        self.assertIn(
            "Possible Cartesian product",
            review_sql("SELECT a.id FROM a, b WHERE a.id = 1")["review"],
        )

    def test_optional_account(self):

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE GL_JE_HEADERS(LEDGER_ID, JE_HEADER_ID, STATUS, CURRENCY_CODE);
            CREATE TABLE GL_JE_LINES(JE_HEADER_ID, JE_LINE_NUM, EFFECTIVE_DATE, CODE_COMBINATION_ID, ENTERED_DR, ENTERED_CR, ACCOUNTED_DR, ACCOUNTED_CR);
            CREATE TABLE GL_CODE_COMBINATIONS(CODE_COMBINATION_ID, CHART_OF_ACCOUNTS_ID);
            INSERT INTO GL_JE_HEADERS VALUES(1,2,'P','USD');
            INSERT INTO GL_JE_LINES VALUES(2,1,3,4,10,0,10,0),(2,2,3,5,0,10,0,10);
            INSERT INTO GL_CODE_COMBINATIONS VALUES(4,6);
        """)
        legacy = plan("gl-journal")["sql"]
        self.assertIn("c.CODE_COMBINATION_ID(+) = l.CODE_COMBINATION_ID", legacy)
        # SQLite lacks (+). Translate only this fixture's optional predicate.
        condition = "c.CODE_COMBINATION_ID(+) = l.CODE_COMBINATION_ID"
        translated = legacy.replace(
            ",\n       GL_CODE_COMBINATIONS c",
            " LEFT JOIN GL_CODE_COMBINATIONS c ON " + condition.replace("(+)", ""),
        ).replace("AND " + condition, "")
        binds = {"P_LEDGER_ID": 1, "P_FROM": 3, "P_TO": 3}
        rows = db.execute(translated, binds).fetchall()
        self.assertEqual([r[7] for r in rows], [6, None])
        self.assertEqual(
            rows,
            db.execute(
                plan("gl-journal", {"join_style": "ansi"})["sql"], binds
            ).fetchall(),
        )

    def test_skill_parity(self):
        for name in ("sql", "rtf", "xls", "xsl", "report"):
            path = Path("skills") / ("build-" + name) / "SKILL.md"
            self.assertEqual(
                (ROOT / ".agents" / path).read_bytes(),
                (ROOT / ".claude" / path).read_bytes(),
            )

    def test_sql_profiles(self):
        for profile in [*PROFILES, *RECIPES]:
            with self.subTest(profile=profile):
                dest = self.path / profile
                build("build-sql", dest, profile=profile)
                result = review_sql((dest / "dataset.sql").read_text())
                controls = review_sql((dest / "controls.sql").read_text())
                self.assertEqual(result["binds"], controls["binds"])
                self.assertEqual(
                    set(result["binds"]),
                    set(json.loads((dest / "parameters.json").read_text())),
                )
                self.assertFalse((dest / "bu_lov.draft.sql").exists())

    def test_unknown_column(self):
        with self.assertRaises(ValueError):
            query("ap", ["UNVERIFIED_FIELD"])

    def test_read_only(self):
        for sql in (
            "DELETE FROM t",
            "SELECT a FROM t FOR UPDATE",
            "SELECT a FROM t; SELECT b FROM t",
        ):
            with self.assertRaises(ValueError):
                review_sql(sql)

    def test_join_scope_and_duplicate_check(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE AP_INVOICES_ALL(INVOICE_ID,INVOICE_NUM,INVOICE_DATE,ORG_ID,INVOICE_CURRENCY_CODE);
        CREATE TABLE AP_INVOICE_LINES_ALL(INVOICE_ID,LINE_NUMBER,LINE_TYPE_LOOKUP_CODE,AMOUNT);
        CREATE TABLE TEST_SCOPE(BU_ID);
        INSERT INTO TEST_SCOPE VALUES (1),(1);
        INSERT INTO AP_INVOICES_ALL VALUES(1,'A',3.99,1,'USD'),(2,'B',4,1,'USD'),(3,'C',3,2,'EUR');
        INSERT INTO AP_INVOICE_LINES_ALL VALUES(1,1,'ITEM',100),(1,2,'TAX',10),(2,1,'ITEM',5),(3,1,'ITEM',40);
        """)
        spec = plan(
            "ap-lines",
            {
                "access": {
                    "view": "TEST_SCOPE",
                    "column": "BU_ID",
                    "review_id": "fixture",
                }
            },
        )
        args = {"P_BU_ID": 1, "P_FROM": 2, "P_TO": 3}
        self.assertEqual([row[-1] for row in db.execute(spec["sql"], args)], [100, 10])
        self.assertEqual(db.execute(spec["sql"], dict(args, P_BU_ID=2)).fetchall(), [])
        self.assertEqual(db.execute(spec["control"], args).fetchall(), [])
        db.execute("INSERT INTO AP_INVOICE_LINES_ALL VALUES(1,1,'ITEM',100)")
        self.assertEqual(db.execute(spec["control"], args).fetchall(), [(1, 1, 2)])

    def test_snapshot_boundaries(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE FA_BOOKS(ASSET_ID,BOOK_TYPE_CODE,DATE_EFFECTIVE,DATE_INEFFECTIVE,COST);
        CREATE TABLE FA_ADDITIONS_B(ASSET_ID,ASSET_NUMBER);
        INSERT INTO FA_ADDITIONS_B VALUES(1,'A');
        INSERT INTO FA_BOOKS VALUES(1,'B',1,10,100),(1,'B',10,NULL,200);
        CREATE TABLE PER_ALL_ASSIGNMENTS_M(ASSIGNMENT_ID,BUSINESS_GROUP_ID,ASSIGNMENT_TYPE,ORGANIZATION_ID,EFFECTIVE_START_DATE,EFFECTIVE_END_DATE,EFFECTIVE_SEQUENCE,EFFECTIVE_LATEST_CHANGE);
        INSERT INTO PER_ALL_ASSIGNMENTS_M VALUES(1,9,'E',1,1,10,1,'N'),(1,9,'E',1,1,10,2,'Y');
        """)
        rows = db.execute(plan("fa-book")["sql"], {"P_AS_OF": 10, "P_BOOK": "B"})
        self.assertEqual([r[-1] for r in rows], [200])
        rows = db.execute(
            plan("hcm-assignment")["sql"], {"P_AS_OF": 10, "P_BUSINESS_GROUP_ID": 9}
        )
        self.assertEqual([r[-1] for r in rows], [2])

    def test_bad_samples(self):
        xml = (EX / "invoices.xml").read_text()
        fixture = self.path / "input.xml"
        for sample in (
            xml.replace("AMOUNT", "VALUE"),
            xml.replace("125.50", "NaN"),
            xml.replace("EUR", "usd"),
            "<!DOCTYPE DATA_DS>" + xml,
        ):
            fixture.write_text(sample)
            with self.assertRaises(ValueError):
                build(
                    "build-xls",
                    self.path / "reject",
                    fixture,
                    EX / "mapping.json",
                    ["AMOUNT"],
                    split="CCY",
                )

    def test_duplicate_header(self):
        fields = query("ap")[2]
        mapping = self.path / "mapping.json"
        mapping.write_text(json.dumps({"group": "/ROOT/ROW", "fields": fields}))
        row = "<ROW>" + "".join(f"<{f}>1</{f}>" for f in fields) + "</ROW>"
        sample = self.path / "sample.xml"
        sample.write_text("<ROOT>" + row * 2 + "</ROOT>")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            build("build-report", self.path / "dupe", sample, mapping, profile="ap")

    def test_mapped_fields_only(self):
        sample = self.path / "fixture.xml"
        sample.write_text(
            (EX / "invoices.xml")
            .read_text()
            .replace("</G_INVOICE>", "<EXTRA>HIDDEN</EXTRA></G_INVOICE>")
        )
        for version in ("1.0", "2.0"):
            folder = self.path / version
            build(
                "build-xsl",
                folder,
                sample,
                EX / "mapping.json",
                ["AMOUNT"],
                split="CCY",
                version=version,
            )
            self.assertNotIn("HIDDEN", (folder / "grouped.xml").read_text())
            self.assertEqual(
                etree.parse(folder / "result.xml").xpath("//REFERENCE/text()"),
                ["001", "002", "003"],
            )
            self.assertEqual(
                etree.parse(folder / "grouped.xml").xpath("//REFERENCE/text()"),
                ["001", "003", "002"],
            )

    def test_templates(self):
        for kind in ["xls", "rtf"]:
            build(
                "build-" + kind,
                self.path / kind,
                EX / "invoices.xml",
                EX / "mapping.json",
                ["AMOUNT"],
            )
        self.assertIn(
            "XDO_?REFERENCE?", review_xls(self.path / "xls/layout.xls")["names"]
        )
        self.assertIn(
            "for-each:G_INVOICE",
            review_rtf(self.path / "rtf/layout.rtf")["inline_instructions"],
        )

    @unittest.skipUnless(LIB, "Set OFRS_JLIB for Publisher rendering")
    def test_publisher(self):
        out = self.path / "render"
        spec = read(EX / "invoices.json")
        build(
            "build-report",
            out,
            EX / "invoices.xml",
            EX / "mapping.json",
            spec["numeric"],
            lib=Path(LIB),
            split="CCY",
            config=spec,
        )
        checks = json.loads((out / "reconciliation.json").read_text())["controls"]
        self.assertEqual([r["pdf_total"] for r in checks], ["120.25", "80.00"])
        self.assertEqual(
            xlrd.open_workbook(str(out / "preview.xls"))
            .sheet_by_name("USD")
            .col_values(0, 3, 5),
            ["001", "003"],
        )
