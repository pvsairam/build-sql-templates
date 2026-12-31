"""Local financial controls for explicitly declared currency totals."""

import json
from decimal import ROUND_HALF_UP, Decimal

import xlrd
from pypdf import PdfReader
from review import formulas


def verify(out, root, split, metric, decimals, command, rendered):
    groups = {}
    for row in root:
        value = Decimal(row.findtext(metric))
        if not value.is_finite():
            raise ValueError("Nonfinite control amount")
        groups.setdefault(row.findtext(split), []).append(value)
    report = {"measure": metric, "scope": split, "rows": len(root), "controls": []}
    xls = rendered and command in ("build-xls", "build-report")
    pdf = rendered and command in ("build-rtf", "build-report")
    if xls:
        workbook = xlrd.open_workbook(str(out / "preview.xls"))
        ranges = list(formulas(out / "preview.xls"))
        if ranges != [(3, 2 + len(v)) for v in groups.values()]:
            raise ValueError("Unexpected SUM range in rendered workbook")
    if pdf:
        text = " ".join(
            " ".join(
                p.extract_text() for p in PdfReader(out / "preview.pdf").pages
            ).split()
        )
        import re

        totals = re.findall(r"(?<!\w)Total\s+(-?[\d,]+(?:\.\d+)?)", text)
        if len(totals) != len(groups):
            raise ValueError("Missing or extra PDF totals")
    mapping = json.loads((out / "mapping.json").read_text())
    for i, (currency, values) in enumerate(groups.items()):
        amount = sum(values, Decimal(0))
        control = {
            "currency": currency,
            "count": len(values),
            "source_total": str(amount),
        }
        if xls:
            sheet = workbook.sheet_by_name(currency)
            col = mapping["fields"].index(metric)
            rendered_values = sheet.col_values(col, 3, sheet.nrows - 1)
            if len(rendered_values) != len(values) or not all(
                isinstance(v, (int, float)) for v in rendered_values
            ):
                raise ValueError("Workbook row or type mismatch")
            actual = sum((Decimal(str(v)) for v in rendered_values), Decimal(0))
            if actual != amount:
                raise ValueError("Rendered worksheet control mismatch")
            control.update(xls_detail_sum=str(actual), formula_range="verified")
        if pdf:
            printed = Decimal(totals[i].replace(",", ""))
            if printed != amount.quantize(
                Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP
            ):
                raise ValueError("Printed total mismatch")
            control["pdf_total"] = str(printed)
        report["controls"].append(control)
    (out / "reconciliation.json").write_text(json.dumps(report, indent=2))
