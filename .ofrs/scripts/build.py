"""Local report builder. No database connection or deployment."""

import argparse
import json
import re
import subprocess
from pathlib import Path

import sqlglot
from jsonschema import validate
from layouts import rtf, xls
from lxml import etree as E

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    "ar": (
        "RA_CUSTOMER_TRX_ALL",
        "CUSTOMER_TRX_ID",
        "TRX_NUMBER",
        "ORG_ID",
        "TRX_DATE",
        "INVOICE_CURRENCY_CODE",
        None,
    ),
    "receipt": (
        "AR_CASH_RECEIPTS_ALL",
        "CASH_RECEIPT_ID",
        "RECEIPT_NUMBER",
        "ORG_ID",
        "RECEIPT_DATE",
        "CURRENCY_CODE",
        "AMOUNT",
    ),
    "payment": (
        "AP_CHECKS_ALL",
        "CHECK_ID",
        "CHECK_NUMBER",
        "ORG_ID",
        "CHECK_DATE",
        "CURRENCY_CODE",
        "AMOUNT",
    ),
    "req": (
        "POR_REQUISITION_HEADERS_ALL",
        "REQUISITION_HEADER_ID",
        "REQUISITION_NUMBER",
        "REQ_BU_ID",
        "CREATION_DATE",
        "DOCUMENT_STATUS",
        None,
    ),
    "ap": (
        "AP_INVOICES_ALL",
        "INVOICE_ID",
        "INVOICE_NUM",
        "ORG_ID",
        "INVOICE_DATE",
        "INVOICE_CURRENCY_CODE",
        "INVOICE_AMOUNT",
    ),
    "po": (
        "PO_HEADERS_ALL",
        "PO_HEADER_ID",
        "SEGMENT1",
        "PRC_BU_ID",
        "CREATION_DATE",
        "CURRENCY_CODE",
        None,
    ),
}


def query(profile, extras=()):
    table, key, number, bu, date, currency, amount = PROFILES[profile]
    cols = [key, number, bu, date, currency] + ([amount] if amount else [])
    metadata = json.loads((ROOT / "knowledge/objects.json").read_text())[table]
    cols.extend(extras)
    unknown = set(cols) - set(metadata["columns"])
    if unknown:
        raise ValueError(
            "Missing Oracle column reference: " + ", ".join(sorted(unknown))
        )
    sql = (
        "SELECT "
        + ",\n       ".join("h." + c + " AS " + c for c in cols)
        + f"\n  FROM {table} h\n WHERE h.{bu} = :P_BU_ID"
        + f"\n   AND h.{date} >= :P_FROM\n   AND h.{date} < :P_TO + 1"
        + f"\n ORDER BY h.{date}, h.{key}"
    )
    statements = sqlglot.parse(sql, read="oracle")
    if len(statements) != 1 or statements[0].key != "select":
        raise ValueError("Expected one SELECT")
    return sql, metadata["source"], cols


def parse(data):
    root = E.fromstring(
        data,
        E.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, recover=False
        ),
    )
    if root.getroottree().docinfo.doctype:
        raise ValueError("DOCTYPE is unsupported")
    return root


def read_fixture(xml, mapping, numeric):
    spec = json.loads(mapping.read_text(encoding="utf-8-sig"))
    validate(spec, json.loads((ROOT / "schemas/mapping.schema.json").read_text()))
    parts = spec["group"].strip("/").split("/")
    fields = spec["fields"]
    if (
        len(parts) != 2
        or len(fields) > 12
        or len({x.upper() for x in fields}) != len(fields)
    ):
        raise ValueError("Expected /ROOT/GROUP and 1 to 12 unique fields")
    if not all(re.fullmatch("[A-Za-z_][A-Za-z_0-9]{0,62}", n) for n in parts + fields):
        raise ValueError("Unsupported XML names")
    if not set(numeric) <= set(fields):
        raise ValueError("Unknown numeric field")
    data = xml.read_bytes()
    root = parse(data)
    if root.tag != parts[0] or any(row.tag != parts[1] for row in root):
        raise ValueError("Unexpected root or group")
    for row in root:
        for key in fields:
            if len(row.findall(key)) != 1 or len(row.find(key)):
                raise ValueError("Missing, repeated or nested " + key)
            if key in numeric and not re.fullmatch(
                r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)", row.findtext(key)
            ):
                raise ValueError("Invalid number")
    return data, spec, root, parts[1], fields


def transform(output, root, group, fields, version):
    ns = "http://www.w3.org/1999/XSL/Transform"
    tag = lambda n: "{" + ns + "}" + n
    style = E.Element(tag("stylesheet"), nsmap={"xsl": ns}, version=version)
    E.SubElement(style, tag("output"), method="xml", encoding="UTF-8", indent="yes")
    body = E.SubElement(E.SubElement(style, tag("template"), match="/"), "ROWS")
    row = E.SubElement(
        E.SubElement(body, tag("for-each"), select="/" + root.tag + "/" + group), "ROW"
    )
    E.SubElement(row, tag("call-template"), name="ofrs_fields")
    named = E.SubElement(style, tag("template"), name="ofrs_fields")
    for name in fields:
        E.SubElement(E.SubElement(named, name), tag("value-of"), select=name)
    from copy import deepcopy

    fragment = E.Element(tag("stylesheet"), nsmap={"xsl": ns}, version=version)
    fragment.append(deepcopy(named))
    (output / "subtemplate.xsl").write_bytes(E.tostring(fragment, pretty_print=True))
    path = output / "transform.xsl"
    path.write_bytes(
        E.tostring(style, pretty_print=True, xml_declaration=True, encoding="UTF-8")
    )
    if version == "1.0":
        result = E.XSLT(style, access_control=E.XSLTAccessControl.DENY_ALL)(root)
        (output / "result.xml").write_bytes(bytes(result))
    else:
        # Generated stylesheet only. Never invoke an arbitrary supplied stylesheet.
        from saxonche import PySaxonProcessor

        with PySaxonProcessor(license=False) as proc:
            executable = proc.new_xslt30_processor().compile_stylesheet(
                stylesheet_text=E.tostring(style, encoding="unicode")
            )
            node = proc.parse_xml(xml_text=E.tostring(root, encoding="unicode"))
            (output / "result.xml").write_text(
                executable.transform_to_string(xdm_node=node), encoding="utf-8"
            )
    result = parse((output / "result.xml").read_bytes())

    def values(rows):
        return [[r.findtext(k) for k in fields] for r in rows]

    if result.tag != "ROWS" or values(result) != values(root):
        raise ValueError("Transformation changed detail values")
    save(output / "result.mapping.json", {"group": "/ROWS/ROW", "fields": fields})


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def requested_join_style(request):
    text = request.lower().replace("-", " ")
    if re.search(r"\b(no|without|avoid|not|don't|do not use) (ansi|new style)\b", text):
        return "legacy"
    if re.search(r"\b(ansi|new style|modern joins?|explicit joins?)\b", text):
        return "ansi"
    if "(+)" in text or re.search(
        r"\b(legacy|old style|traditional|comma joins?)\b", text
    ):
        return "legacy"
    return None


def build(
    command,
    out,
    xml=None,
    mapping=None,
    numeric=(),
    profile=None,
    lib=None,
    version="1.0",
    split=None,
    graph=None,
    request=None,
    add=(),
    catalog=None,
    approval=None,
    config=None,
    join_style=None,
):
    from profiles import RECIPES, plan, write_plan

    config = dict(config or {})
    join_style = join_style or requested_join_style(request or "")
    if join_style is not None:
        config["join_style"] = join_style
    evidence = {
        "status": "Local observations only. Confirm metadata, grain, access and business rules on the target tenant."
    }
    g = None
    extras = []
    if request:
        from evidence import intent

        detected, inferred = intent(request)
        if profile and profile != detected:
            raise ValueError("Request conflicts with profile")
        profile = detected
        add = list(add) + inferred
        evidence["interpretation"] = {
            "profile": profile,
            "optional_columns": add,
            "scope": "Recognized keywords only. Check all other requirements manually.",
        }
    if (add or approval or catalog or request) and not graph:
        raise ValueError("Supply --graph for catalog features")
    if bool(approval) != bool(catalog):
        raise ValueError("Supply both --approval and --catalog")
    advanced = profile in RECIPES
    if advanced and add:
        raise ValueError("Advanced profiles have fixed projections")
    if not advanced and ("access" in config or "flexfield" in config):
        raise ValueError("This setting requires an advanced profile")
    if profile and not advanced and profile not in PROFILES:
        raise ValueError("Unknown profile")
    contract = plan(profile, config) if advanced else None
    if contract:
        config.setdefault("title", contract["title"])
    try:
        if graph:
            from evidence import candidates, extra_columns, preferred_fields, ro

            g = ro(graph)
            evidence["catalog_index_sha256"] = g.execute(
                "select value from provenance where key=?", ("catalog_index_sha256",)
            ).fetchone()[0]
            if advanced:
                from evidence import observe

                evidence["tables"] = [
                    observe(g, t, contract["columns"]) for t in contract["sources"]
                ]
            elif profile:
                extras, evidence["sql"] = extra_columns(g, profile, add)
            elif add:
                raise ValueError("Additional columns need a profile")
            if command == "build-sql" and approval:
                raise ValueError("Template approval requires a layout")

        sql = command in ("build-sql", "build-datamodel")
        if sql and not advanced and profile not in PROFILES:
            raise ValueError(
                "Choose a supported --profile or a catalog-backed --request"
            )
        if not sql:
            data, spec, root, group, fields = read_fixture(xml, mapping, numeric)
        if (
            command == "build-report"
            and profile
            and set(fields)
            != set(contract["columns"] if advanced else query(profile, extras)[2])
        ):
            raise ValueError("Fixture aliases differ from SQL profile")
        if g is not None and not sql:
            kinds = (
                ["rtf", "xls", "xsl"] if command == "build-report" else [command[6:]]
            )
            table = (
                next(iter(contract["sources"]))
                if advanced
                else (PROFILES[profile][0] if profile else None)
            )
            evidence["layout_candidates"] = candidates(g, table, fields, kinds)
            if approval:
                fields, evidence["applied_order"] = preferred_fields(
                    g, catalog, approval, fields
                )
                spec["fields"] = fields
    finally:
        if g is not None:
            g.close()
    if not sql:
        from settings import style

        style(config, fields, split, numeric, version)
        if profile and command == "build-report":
            grain = contract["grain"] if contract else [PROFILES[profile][1]]
            keys = [tuple(r.findtext(k) for k in grain) for r in root]
            if len(set(keys)) != len(keys) or any(not all(k) for k in keys):
                raise ValueError("Duplicate or empty reporting key")
    if not advanced and (sql or (command == "build-report" and profile)):
        header = query(profile, extras)
    out.mkdir(parents=True, exist_ok=False)
    save(
        out / "run.json",
        {
            "config": {
                k: (Path(v).name if k == "logo" else v) for k, v in config.items()
            },
            "profile": profile,
            "version": version,
            "numeric": numeric,
            "split": split,
        },
    )
    if graph:
        save(out / "evidence.json", evidence)
    review = [
        "# Local checks",
        "Draft for target environment. No tenant execution or deployment.",
    ]
    if graph:
        review.append(
            "See evidence.json for source IDs. Catalog evidence is not tenant verification."
        )
        if extras:
            review.append(
                "Draft additional columns requiring target metadata confirmation: "
                + ", ".join(extras)
            )
        if approval:
            review.append(
                "Only matching field order was imported from the pinned template."
            )
    if advanced and command in ("build-sql", "build-report", "build-datamodel"):
        write_plan(out, contract)
        review.extend(
            [
                contract["note"],
                contract["row_access"],
                "Run controls.sql on an authorized connection. Expect zero duplicate keys.",
            ]
        )
    elif sql or (command == "build-report" and profile):
        code, source, cols = header
        (out / "dataset.sql").write_text(code)
        save(
            out / "contract.json",
            {
                "grain": [cols[0]],
                "sources": {PROFILES[profile][0]: source},
                "row_access": "Require an approved scope predicate and secured parameter values before deployment.",
            },
        )
        from review import review_sql

        save(out / "sql-review.json", review_sql(code))
        (out / "controls.sql").write_text(
            "SELECT COUNT(*) AS ROWS_FOUND, COUNT(DISTINCT "
            + cols[0]
            + ") AS KEYS_FOUND FROM (\n"
            + code.split("\n ORDER BY")[0]
            + "\n)"
        )
        save(
            out / "parameters.json",
            {
                "P_BU_ID": "NUMBER required",
                "P_FROM": "DATE midnight inclusive",
                "P_TO": "DATE midnight inclusive",
            },
        )
        review.extend(
            [
                "Oracle dialect parsed. Header key " + cols[0] + ". No child joins.",
                "Use an authorized list of values and enforce access separately in the dataset.",
                "Check distinct keys, inclusive end date, excluded BUs and independent currency controls. See docs/usage.md.",
            ]
        )
    if graph and (out / "dataset.sql").exists():
        from advisor import recommend

        save(
            out / "recommendations.json",
            recommend(graph, (out / "dataset.sql").read_text()),
        )
    if not sql:
        save(out / "mapping.json", spec)
        (out / "input.xml").write_bytes(data)
        review.append(f"Validated {len(root)} rows against {spec['group']}.")
        if command in ("build-report", "build-xsl"):
            transform(out, root, group, fields, version)
            review.append("XSLT " + version + " executed and field values reconciled.")
        if split:
            from grouping import grouped

            grouped(
                out,
                root,
                group,
                split,
                version,
                fields,
                numeric,
                config.get("subgroup"),
            )
            review.append(
                "Use grouped.xml from group.xsl with the templates. Group key " + split
            )
        elif len(root) > 65533 and command in ("build-xls", "build-report"):
            raise ValueError("Use --split or reduce input size")
        for kind, writer in [("rtf", rtf), ("xls", xls)]:
            if command not in ("build-report", "build-" + kind):
                continue
            writer(out / ("layout." + kind), group, fields, numeric, split, config)
            review.append(kind + " template written.")
            if lib:
                proc = subprocess.run(
                    [
                        "java",
                        "-cp",
                        str(lib / "*"),
                        "groovy.ui.GroovyMain",
                        str(ROOT / "scripts/preview.groovy"),
                        str(out.resolve()),
                        kind,
                        "grouped.xml" if split else "input.xml",
                    ],
                    check=False,
                    capture_output=True,
                    timeout=90,
                )
                log = proc.stdout + proc.stderr
                (out / (kind + ".log")).write_bytes(log)
                preview = out / ("preview.pdf" if kind == "rtf" else "preview.xls")
                if proc.returncode or b"SEVERE" in log or not preview.stat().st_size:
                    raise RuntimeError("Inspect " + kind + ".log")
                review.append(
                    "Local Publisher generated "
                    + preview.name
                    + ". Verify content before use."
                )
        if split and config.get("total"):
            from reconcile import verify

            verify(
                out,
                root,
                split,
                config["total"],
                config.get("decimals", 2),
                command,
                bool(lib),
            )
            review.append(
                "See reconciliation.json for source totals and available runtime comparisons."
            )
    if command == "build-datamodel" or (
        command == "build-report" and profile and config.get("model_name")
    ):
        from datamodel import package

        result = package(out, config, numeric)
        review.append(
            "Data model " + result["file"] + " checked locally. " + result["deployment"]
        )
    (out / "review.md").write_text("\n\n".join(review), encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "command",
        choices=[
            "build-" + x for x in ("sql", "rtf", "xls", "xsl", "report", "datamodel")
        ],
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--profile", metavar="PROFILE")
    p.add_argument("--xml", type=Path)
    p.add_argument("--mapping", type=Path)
    p.add_argument("--numeric", nargs="*")
    p.add_argument(
        "--lib", type=Path, help="Trusted Oracle Template Builder jlib directory"
    )
    p.add_argument("--version", choices=["1.0", "2.0"])
    p.add_argument("--split", help="Text field for section and worksheet grouping")
    p.add_argument("--graph", type=Path, help="Use a local catalog graph for evidence")
    p.add_argument("--catalog", type=Path)
    p.add_argument("--approval", type=Path)
    p.add_argument("--join-style", choices=("legacy", "ansi"))
    p.add_argument("--request")
    p.add_argument("--add", nargs="+", default=[])
    p.add_argument("--spec", type=Path)
    args = p.parse_args()
    from settings import configure

    configure(args)
    if args.command not in ("build-sql", "build-datamodel") and not (
        args.xml and args.mapping
    ):
        p.error("--xml and --mapping are required")
    build(**vars(args))
