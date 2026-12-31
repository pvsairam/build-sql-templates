"""Generate a deterministic preprocessing stylesheet for grouped layouts."""

import re
from collections import OrderedDict

from lxml import etree as E


def grouped(out, root, group, key, version, fields, numeric, sub=None):
    if key not in fields or key in numeric or not len(root):
        raise ValueError("A nonempty, nonnumeric grouping column is required")
    groups = OrderedDict()
    seen = set()
    for row in root:
        value = row.findtext(key)
        if (
            not re.fullmatch(r"[\w .&()-]{1,31}", value)
            or value != value.strip()
            or value.casefold() in {"xdo_metadata", "history"}
            or len(value.encode("utf-16-le")) > 62
        ):
            raise ValueError("Unsafe sheet name")
        if value not in groups and value.casefold() in seen:
            raise ValueError("Duplicate worksheet name")
        seen.add(value.casefold())
        groups.setdefault(value, []).append(row)
    if len(groups) > 255 or max(map(len, groups.values())) > 65530:
        raise ValueError("Split the source into smaller workbooks")
    ns = "http://www.w3.org/1999/XSL/Transform"

    def tag(n):
        return "{" + ns + "}" + n

    style = E.Element(tag("stylesheet"), nsmap={"xsl": ns}, version=version)
    E.SubElement(style, tag("output"), method="xml", encoding="UTF-8")
    path = "/" + root.tag + "/" + group
    if version == "1.0":
        E.SubElement(style, tag("key"), name="partition", match=path, use=key)
    body = E.SubElement(E.SubElement(style, tag("template"), match="/"), "GROUPED")
    if version == "1.0":
        loop = E.SubElement(
            body,
            tag("for-each"),
            select=path
            + "[generate-id()=generate-id(key('partition',"
            + key
            + ")[1])]",
        )
        rows = "key('partition'," + key + ")"
    else:
        loop = E.SubElement(
            body, tag("for-each-group"), select=path, **{"group-by": key}
        )
        rows = "current-group()"
    bucket = E.SubElement(loop, "BUCKET", name="{" + key + "}")
    if sub:
        if any(not (r.findtext(sub) or "").strip() for r in root):
            raise ValueError("Blank subgroup")
        nested = E.SubElement(
            bucket, tag("for-each-group"), select=rows, **{"group-by": sub}
        )
        section = E.SubElement(nested, "SECTION", subkey="{" + sub + "}")
        selected = E.SubElement(section, tag("for-each"), select="current-group()")
    else:
        selected = E.SubElement(bucket, tag("for-each"), select=rows)
    detail = E.SubElement(selected, group)
    for name in fields:
        E.SubElement(E.SubElement(detail, name), tag("value-of"), select=name)
    code = E.tostring(style, pretty_print=True, encoding="UTF-8")
    (out / "group.xsl").write_bytes(code)
    if version == "1.0":
        raw = bytes(E.XSLT(style, access_control=E.XSLTAccessControl.DENY_ALL)(root))
    else:
        from saxonche import PySaxonProcessor

        with PySaxonProcessor(license=False) as proc:
            exe = proc.new_xslt30_processor().compile_stylesheet(
                stylesheet_text=code.decode()
            )
            raw = exe.transform_to_string(
                xdm_node=proc.parse_xml(xml_text=E.tostring(root, encoding="unicode"))
            ).encode()
    result = E.fromstring(raw)
    if [g.get("name") for g in result] != list(groups):
        raise ValueError("Group order changed")
    for bucket, rows in zip(result, groups.values()):

        def vals(records):
            return [[r.findtext(f) for f in fields] for r in records]

        actual = bucket
        if sub:
            by_key = OrderedDict()
            for r in rows:
                by_key.setdefault(r.findtext(sub), []).append(r)
            if list(by_key) != [section.get("subkey") for section in bucket]:
                raise ValueError("Subgroup order changed")
            rows = [r for batch in by_key.values() for r in batch]
            actual = [r for section in bucket for r in section]
        if vals(actual) != vals(rows):
            raise ValueError("Group reconciliation failed")
    (out / "grouped.xml").write_bytes(raw)
    return result
