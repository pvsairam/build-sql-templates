"""Create local BI Publisher 2.1 model packages. Never call a tenant."""

import hashlib
import json
import re
import zipfile
from urllib.parse import quote

import sqlglot
from lxml import etree as E
from review import review_sql

NS = "http://xmlns.oracle.com/oxp/xmlp"


def encode(node):
    return E.tostring(node, encoding="UTF-8", pretty_print=True, xml_declaration=True)


def parse(raw):
    root = E.fromstring(
        raw, E.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    )
    if root.getroottree().docinfo.doctype:
        raise ValueError("Doctype not supported")
    return root


def field_type(field, numeric):
    if field in numeric or field in {
        "COST",
        "AMOUNT",
        "EXTENDED_AMOUNT",
        "QUANTITY",
        "TRANSACTION_QUANTITY",
        "UNIT_PRICE",
        "ACCOUNTED_DR",
        "ACCOUNTED_CR",
        "ENTERED_DR",
        "ENTERED_CR",
        "INVOICE_AMOUNT",
    }:
        return "xsd:double"
    if field.endswith("_DATE") or field in ("DATE_EFFECTIVE", "DATE_INEFFECTIVE"):
        return "xsd:date"
    return "xsd:string"


def package(out, config, numeric):
    sql = (out / "dataset.sql").read_text()
    params = json.loads((out / "parameters.json").read_text())
    aliases = sqlglot.parse_one(sql, read="oracle").named_selects
    spec = (
        json.loads((out / "mapping.json").read_text())
        if (out / "mapping.json").exists()
        else {"group": "/DATA_DS/G_DETAIL", "fields": aliases}
    )
    if set(spec["fields"]) != set(aliases) or len(aliases) != len(set(aliases)):
        raise ValueError("Alias mismatch")
    root_name, group = spec["group"].strip("/").split("/")
    source = config.get("datasource", "REPLACE_WITH_APPROVED_SOURCE")
    name = config.get("model_name", "OFRS_Detail")
    folder = config.get("folder", "/shared/Custom/OFRS")
    if not re.fullmatch(r"/shared/Custom(?:/[A-Za-z0-9_-]+)*", folder):
        raise ValueError("Invalid target folder")
    root = E.Element(
        "{" + NS + "}dataModel",
        version="2.1",
        defaultDataSourceRef=source,
        nsmap={None: NS, "xdm": NS, "xsd": "http://www.w3.org/2001/XMLSchema"},
    )

    def sub(node, tag, **attrs):
        return E.SubElement(node, "{" + NS + "}" + tag, **attrs)

    sub(root, "description").text = config.get("title", name)
    props = sub(root, "dataProperties")
    for k, v in {
        "include_parameters": "false",
        "include_null_Element": "true",
        "include_rowsettag": "false",
        "xml_tag_case": "upper",
        "generate_output_format": "xml",
        "sql_query_timeout": "120",
        "enforce_validation_status": "true",
    }.items():
        sub(props, "property", name=k, value=v)
    ds = sub(sub(root, "dataSets"), "dataSet", name="DS_DETAIL", type="complex")
    sub(ds, "sql", dataSourceRef=source).text = E.CDATA(sql)
    output = sub(root, "output", rootName=root_name, uniqueRowName="false")
    structure = sub(
        sub(output, "nodeList", name="data-structure"),
        "dataStructure",
        tagName=root_name,
    )
    group_node = sub(structure, "group", name=group, label=group, source="DS_DETAIL")
    for i, col in enumerate(spec["fields"], 1):
        sub(
            group_node,
            "element",
            name=col,
            value=col,
            label=col,
            dataType=field_type(col, numeric),
            breakOrder="",
            fieldOrder=str(i),
        )
    sub(root, "eventTriggers")
    sub(root, "lexicals")
    parameters = sub(root, "parameters")
    for i, (bind, decl) in enumerate(params.items(), 1):
        kind = {"NUMBER": "integer", "DATE": "date", "VARCHAR2": "string"}[
            decl.split()[0]
        ]
        param = sub(
            parameters,
            "parameter",
            name=bind,
            dataType="xsd:" + kind,
            rowPlacement=str(i),
        )
        if kind == "date":
            sub(
                param,
                "date",
                label=bind,
                format="yyyy-MM-dd HH:mm:ss" if "with time" in decl else "yyyy-MM-dd",
            )
        else:
            sub(param, "input", label=bind)
    for tag in ["valueSets", "bursting", "validations"]:
        sub(root, tag)
    display = sub(root, "display")
    sub(sub(display, "layouts"), "layout", name="DS_DETAIL", left="40px", top="34px")
    sub(display, "groupLinks")
    info = E.Element("metadata")
    entries = E.SubElement(info, "entries")
    for k, v in [
        ("bip:DisplayName", name),
        ("DESCRIPTION", config.get("title", name)),
        ("propertyMap", "1"),
        ("path", quote(folder + "/" + name + ".xdm", safe="")),
    ]:
        entry = E.SubElement(entries, "entry")
        E.SubElement(entry, "key").text = k
        E.SubElement(entry, "value").text = v
    clean = E.Element(root_name)
    if (out / "input.xml").exists():
        for row in parse((out / "input.xml").read_bytes()):
            item = E.SubElement(clean, group)
            for col in spec["fields"]:
                E.SubElement(item, col).text = row.findtext(col)
    sample = encode(clean)
    files = {
        "_datamodel.xdm": encode(root),
        "sample.xml": sample,
        "~metadata.meta": encode(info),
    }
    (out / "_datamodel.xdm").write_bytes(files["_datamodel.xdm"])
    archive = out / (name + ".xdmz")
    with zipfile.ZipFile(archive, "x", 8) as z:
        for filename, body in files.items():
            z.writestr(filename, body)
    verify(archive, sql)
    status = {
        "file": archive.name,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "datasource": source,
        "profile_fields": aliases,
        "parameters": list(params),
        "sample_rows": len(parse(sample)),
        "checks": "Archive, namespace, SELECT aliases, parameters and sample checked locally",
        "deployment": "Blocked pending approved data source, scope, review of field types and Fusion test import",
    }
    (out / "model-review.json").write_text(json.dumps(status, indent=2))
    return status


def verify(archive, expected=None):
    with zipfile.ZipFile(archive) as z:
        if (
            sorted(z.namelist()) != ["_datamodel.xdm", "sample.xml", "~metadata.meta"]
            or z.testzip()
        ):
            raise ValueError("Package entries")
        r = parse(z.read("_datamodel.xdm"))
        sample = parse(z.read("sample.xml"))
        meta = parse(z.read("~metadata.meta"))
    if r.tag != "{" + NS + "}dataModel" or r.get("version") != "2.1":
        raise ValueError("Model format")
    if {e.text for e in meta.findall("./entries/entry/key")} != {
        "bip:DisplayName",
        "DESCRIPTION",
        "propertyMap",
        "path",
    }:
        raise ValueError("Model metadata")
    ds = r.find("./{*}dataSets/{*}dataSet")
    q = ds.find("{*}sql")
    if not q.get("dataSourceRef") or q.get("dataSourceRef") != r.get(
        "defaultDataSourceRef"
    ):
        raise ValueError("Source mismatch")
    sql = q.text
    if expected is not None and sql != expected:
        raise ValueError("SQL changed")
    binds = review_sql(sql)["binds"]
    if sorted(binds) != sorted(n.get("name") for n in r.findall(".//{*}parameter")):
        raise ValueError("Bind mismatch")
    group = r.find(".//{*}group")
    if ds.get("name") != group.get("source") or sample.tag != r.find("{*}output").get(
        "rootName"
    ):
        raise ValueError("Data path")
    cols = [n.get("value") for n in group.findall("{*}element")]
    if sorted(cols) != sorted(sqlglot.parse_one(sql, read="oracle").named_selects):
        raise ValueError("Projection")
    if any(
        row.tag != group.get("name") or not set(cols) <= {e.tag for e in row}
        for row in sample
    ):
        raise ValueError("Sample mapping")
    return True
