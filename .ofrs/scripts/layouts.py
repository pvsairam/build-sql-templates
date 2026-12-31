"""Publisher layouts for a single repeating group of scalar elements."""

from struct import pack

import xlrd
import xlwt


class PublisherBook(xlwt.Workbook):
    # Emit BIFF8 internal SUPBOOK, EXTERNSHEET and workbook-scoped NAME records
    # before the shared string table so xlwt computes sheet offsets correctly.
    def _Workbook__all_links_rec(self):
        def rec(tag, payload):
            return pack("<HH", tag, len(payload)) + payload

        links = rec(0x1AE, pack("<HH", 2, 0x401)) + rec(0x17, pack("<4H", 1, 0, 0, 0))
        for name, left, right in self.ranges:
            ref = pack("<B5H", 0x3B, 0, 3, 3, left, right)
            header = pack("<HBBHHH4B", 0, 0, len(name), len(ref), 0, 0, 0, 0, 0, 0)
            links += rec(0x18, header + b"\0" + name.encode("ascii") + ref)
        return links


def labels(fields):
    if "INVOICE_ID" not in fields:
        return {}
    return {
        "INVOICE_ID": "Invoice ID",
        "INVOICE_NUM": "Invoice no.",
        "ORG_ID": "BU ID",
        "INVOICE_DATE": "Invoice date",
        "INVOICE_CURRENCY_CODE": "Currency",
        "INVOICE_AMOUNT": "Amount",
        "VENDOR_ID": "Supplier ID",
        "VENDOR_SITE_ID": "Site ID",
    }


def measure(split, fields, numeric):
    for key, value in [
        ("CCY", "AMOUNT"),
        ("INVOICE_CURRENCY_CODE", "INVOICE_AMOUNT"),
        ("INVOICE_CURRENCY_CODE", "AMOUNT"),
        ("CURRENCY_CODE", "AMOUNT"),
    ]:
        if split == key and key in fields and value in numeric:
            return value


def xls(path, group, fields, numeric, split=None, config=None):
    config = config or {}
    captions = {**labels(fields), **config.get("labels", {})}
    metric = config.get("total") or measure(split, fields, numeric)
    book = PublisherBook()
    fmt = "#,##0" + (
        "." + "0" * config.get("decimals", 2) if config.get("decimals", 2) else ""
    )
    if "accent" in config:
        book.set_colour_RGB(18, *bytes.fromhex(config["accent"]))
    sheet = book.add_sheet("Report")
    meta = book.add_sheet("XDO_METADATA")
    for tab in (sheet, meta):
        # Publisher expects ROW records immediately after DIMENSIONS.
        tab._Worksheet__print_settings_rec = lambda: b""
        tab._Worksheet__protection_rec = lambda: b""
        dimensions = tab._Worksheet__dimensions_rec()
        tab._Worksheet__dimensions_rec = lambda: b""

        def block(tab=tab, dimensions=dimensions):
            rows = sorted(tab.rows.items())
            heads = b"".join(row.get_row_biff_data() for _, row in rows)
            cells = [row.get_cells_biff_data() for _, row in rows]
            data = heads + b"".join(cells)
            offsets = [len(heads) - 20] + list(map(len, cells[:-1]))
            return (
                dimensions
                + data
                + pack("<HHI", 0xD7, 4 + 2 * len(rows), len(data))
                + pack(f"<{len(rows)}H", *offsets)
            )

        tab._Worksheet__row_blocks_rec = block
    meta.visibility = 1
    for i, (key, value) in enumerate(
        [
            ("BI Publisher Version", "XDO 6.0"),
            ("Version", 1.0),
            ("Template Code", "layout.xls"),
            ("Last Modified Date:", ""),
            ("Last Modified By:", "OFRS"),
            ("", ""),
            ("Data Constraints:", ""),
        ]
    ):
        meta.write(i, 0, key)
        meta.write(i, 1, value)
    if split:
        for i, (k, v) in enumerate(
            [("XDO_SHEET_?", "<?//BUCKET?>"), ("XDO_SHEET_NAME_?", "<?./@name?>")], 7
        ):
            meta.write(i, 0, k)
            meta.write(i, 1, v)
    book.ranges = [(f"XDO_GROUP_?{group}?", 0, len(fields) - 1)]
    title = xlwt.easyxf(
        "font: bold on,height 300,colour white; pattern: pattern solid,fore_colour dark_blue;"
    )
    header = xlwt.easyxf(
        "font: bold on,colour white; pattern: pattern solid,fore_colour teal;"
    )
    sheet.write_merge(
        0,
        0,
        0,
        len(fields) - 1,
        config.get("title", group.replace("_", " ") + "  /  Detail"),
        title,
    )
    if config.get("brand") or config.get("footer"):
        sheet.write_merge(
            1,
            1,
            0,
            len(fields) - 1,
            "   |   ".join(config[k] for k in ("brand", "footer") if config.get(k)),
            xlwt.easyxf("font: bold on,colour dark_blue;"),
        )
    sheet.row(0).height = 530
    sheet.panes_frozen = True
    sheet.horz_split_pos = 3
    for col, field in enumerate(fields):
        book.ranges.append((f"XDO_?{field}?", col, col))
        sheet.col(col).width = 256 * max(
            19, len(field) + 4, 32 if field == "SUPPLIER" else 0
        )
        sheet.write(2, col, captions.get(field, field.replace("_", " ")), header)
        number = field in numeric
        sheet.write(
            3,
            col,
            0 if number else "Text",
            xlwt.easyxf(num_format_str=fmt + ";[Red](" + fmt + ")" if number else "@"),
        )
    if metric:
        from string import ascii_uppercase

        col = fields.index(metric)
        letter = ascii_uppercase[col]
        sheet.write(
            4,
            col,
            xlwt.Formula("SUM(" + letter + "$4:" + letter + "4)"),
            xlwt.easyxf("font: bold on;", num_format_str=fmt),
        )
        sheet.write(4, 0 if col else 1, "Total")
    if config.get("logo"):
        from branding import bitmap

        sheet.insert_bitmap_data(bitmap(config["logo"]), 0, len(fields) - 1, 2, 2)
    book.save(str(path))
    reopened = xlrd.open_workbook(str(path))
    if reopened.biff_version != 80:
        raise ValueError("Expected BIFF8")
    if reopened.sheet_by_name("XDO_METADATA").visibility != 1:
        raise ValueError("Metadata must be hidden")
    for name, a, b in book.ranges:
        obj = reopened.name_map[name.lower()][0]
        sheet, r1, r2, c1, c2 = obj.area2d(clipped=False)
        if (sheet.name, r1, r2, c1, c2) != ("Report", 3, 4, a, b + 1):
            raise ValueError("Invalid Excel name " + name)


def rtf(path, group, fields, numeric, split=None, config=None):
    config = config or {}
    captions = {**labels(fields), **config.get("labels", {})}
    metric = config.get("total") or measure(split, fields, numeric)
    wide = config.get("orientation") == "landscape" or (
        config.get("orientation", "auto") == "auto" and len(fields) > 5
    )
    width = (13600 if wide else 10000) // len(fields)

    def row(header):
        out = r"\trowd\trgaph75\trleft0" + (r"\trhdr" if header else "")
        for i in range(len(fields)):
            out += (
                r"\clcbpat1" if header else r"\clcbpat3"
            ) + rf"\cellx{width * (i + 1)}"
        for field in fields:
            out += r"\pard\intbl\sa90\sb90" + (
                r"\qr\ri120" if field in numeric else r"\ql\li90"
            )
            out += (
                r"\cf2\b " + captions.get(field, field.replace("_", " "))
                if header
                else r"\cf1\b0 "
                + ("<?for-each:" + group + "?>" if field == fields[0] else "")
                + "<?"
                + field
                + "?>"
                + ("<?end for-each?>" if field == fields[-1] else "")
            ) + r"\cell "
        return out + r"\row "

    title = (
        "Invoice register" if group == "G_INV" else group.replace("_", " ") + " detail"
    )
    title = config.get("title", title)
    totals = ""
    if not split and "CCY" in fields and "AMOUNT" in numeric:
        totals = (
            r"\pard\sa120\cf1\b Total by currency\par "
            + "<?for-each-group:"
            + group
            + ";CCY?><?CCY?>  <?sum(current-group()/AMOUNT)?>"
            + r"<?end for-each-group?>\par "
        )
    begin = end = nested = subtotal = ""
    if split:
        begin = (
            r"\pard\cf1\b\fs24 <?for-each:BUCKET?>"
            + captions.get(split, split)
            + r"  <?@name?>\par\pard\fs20\b0\par "
        )
        end = r"\pard <?end for-each?>\par "
        if metric:
            target = (
                ("SECTION/" if config.get("subgroup") else "") + group + "/" + metric
            )
            totals = r"\pard\sa160\b Total  <?sum(" + target + r")?>\par "
        if config.get("subgroup"):
            key = config["subgroup"]
            nested = (
                r"\pard\sb120\sa90\b <?for-each:SECTION?>"
                + captions.get(key, key)
                + r"  <?@subkey?>\par\pard\b0\par "
            )
            subtotal = (
                r"\pard\b Subtotal  <?sum(" + group + "/" + metric + r")?>\par "
                if metric
                else ""
            ) + r"\pard <?end for-each?>\par "
    template = (
        r"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}"
        r"{\colortbl;\red20\green48\blue80;\red255\green255\blue255;\red235\green245\blue247;}"
        r"\paperw12240\paperh15840\margl1080\margr1080\margt1080\margb1080"
        r"{\footer\pard\qr\fs18 Page {\field{\*\fldinst PAGE}{\fldrslt 1}}\par}"
        r"\pard\par\pard\cf1\b\fs32 "
        + title
        + r"\par\pard\fs20\b0\par "
        + begin
        + nested
        + row(True)
        + row(False)
        + subtotal
        + totals
        + end
        + r"\pard\par}"
    )
    if metric and "decimals" in config:
        import re

        fmt = "#,##0" + ("." + "0" * config["decimals"] if config["decimals"] else "")
        template = re.sub(
            r"<\?(sum\([^)]+\)|" + metric + r")\?>",
            lambda m: "<?format-number(" + m.group(1) + ",'" + fmt + "')?>",
            template,
        )
    if config.get("brand"):
        template = template.replace(
            r"{\footer",
            r"{\header\pard\cf1\b\fs18 " + config["brand"] + r"\par}{\footer",
        )
    if config.get("logo"):
        from branding import pict

        logo = pict(config["logo"])
        if config.get("brand"):
            template = template.replace(
                r"\fs18 " + config["brand"], r"\fs18 " + logo + "    " + config["brand"]
            )
        else:
            template = template.replace(
                r"{\footer", r"{\header\pard " + logo + r"\par}{\footer"
            )
    if config.get("footer"):
        template = template.replace(
            r"\fs18 Page ", r"\fs18 " + config["footer"] + r"    /    Page "
        )
    if config.get("accent"):
        red, green, blue = bytes.fromhex(config["accent"])
        template = template.replace(
            r"\red20\green48\blue80", rf"\red{red}\green{green}\blue{blue}"
        )
    if wide:
        template = template.replace(
            r"\paperw12240\paperh15840", r"\landscape\paperw15840\paperh12240"
        ).replace(r"\fs20", r"\fs17")
    path.write_text(template, encoding="ascii")
    if template.count("{") != template.count("}"):
        raise ValueError("Unbalanced RTF groups")
