"""Rank observed SQL and template facts. Do not execute or echo catalog source."""

import argparse
import io
import json
import re
import zlib
from pathlib import Path

import xlrd
from build import PROFILES
from graph import IDENT, digest, ro, xml

TERMS = {
    "ap-lines": r"(?:payables|ap|supplier) invoice lines?",
    "ar-lines": r"(?:receivables|ar|customer) transaction lines?",
    "po-lines": r"purchase order lines?",
    "gl-journal": r"(?:gl|general ledger) journal lines?",
    "fa-book": r"(?:fixed asset|fa|asset) book snapshot",
    "ce-lines": r"bank statement lines?",
    "projects": r"project register",
    "scm-material": r"(?:inventory|material) transactions?",
    "hcm-assignment": r"(?:hcm )?assignment snapshot",
    "ap": r"payables invoices?|ap invoices?|supplier invoices?",
    "ar": r"receivables transactions?|customer transactions?|ar invoices?",
    "receipt": r"cash receipts?|ar receipts?",
    "payment": r"ap payments?|supplier payments?",
    "req": r"purchase requisitions?|requisitions?",
    "po": r"purchase orders?|po headers?",
}
EXTRAS = {
    "supplier id": "VENDOR_ID",
    "supplier site id": "VENDOR_SITE_ID",
    "legal entity id": "LEGAL_ENTITY_ID",
    "invoice type": "INVOICE_TYPE_LOOKUP_CODE",
    "buyer id": "AGENT_ID",
    "party id": "PARTY_ID",
}


def intent(text):
    names = [
        k for k, v in TERMS.items() if re.search(r"\b(?:" + v + r")\b", text.lower())
    ]
    for key in ["ap", "ar", "po"]:
        if key + "-lines" in names and key in names:
            names.remove(key)
    if len(names) != 1:
        raise ValueError("Use exactly one supported business subject or --profile")
    return names[0], [
        v for k, v in EXTRAS.items() if re.search(r"\b" + k + r"\b", text.lower())
    ]


def observe(db, table, fields):
    if not IDENT.fullmatch(table):
        raise ValueError("Invalid object")
    found = {}
    for col, n in db.execute(
        "select b,count(distinct src) from edge where kind='column' and a=? group by b",
        (table,),
    ):
        found[col] = n
    ranks = []
    for item, seq, cols in db.execute(
        """select r.src,r.seq,group_concat(c.b)
        from edge r left join edge c on c.src=r.src and c.seq=r.seq and c.kind='column' and c.a=r.a
        where r.kind='reads' and r.a=? group by r.src,r.seq""",
        (table,),
    ):
        hits = set((cols or "").split(",")) & set(fields)
        ranks.append({"model": item, "query": seq, "matches": sorted(hits)})
    ranks.sort(key=lambda r: (-len(r["matches"]), r["model"], r["query"]))
    joins = db.execute(
        """select a,b,count(distinct src) n from edge
        where kind='equality' and (a glob ? or b glob ?) group by a,b order by n desc,a,b limit 12""",
        (table + ".*", table + ".*"),
    ).fetchall()
    return {
        "table": table,
        "columns": found,
        "queries": ranks[:10],
        "observed_equalities": joins,
        "model_count": len({r["model"] for r in ranks}),
    }


def candidates(db, table, fields, types):
    related = set()
    if table:
        related = {
            n
            for (n,) in db.execute(
                """select distinct cast(l.a as integer)
          from edge r join edge m on cast(m.a as integer)=r.src and m.kind='model'
          join edge l on l.src=m.src and l.kind='layout'
          where r.kind='reads' and r.a=?""",
                (table,),
            )
        }
    groups = {}
    for i, k, h, field in db.execute(
        "select n.id,n.kind,n.sha,e.a from node n left join edge e on e.src=n.id and e.kind='binds' where n.kind in ('rtf','xls','xsl')"
    ):
        if k in types:
            if i not in groups:
                groups[i] = (k, h, set())
            if field:
                groups[i][2].add(field)
    results = []
    for i, (kind, sha, names) in groups.items():
        overlap = names.intersection(fields)
        if not overlap and i not in related:
            continue
        results.append(
            {
                "id": i,
                "format": kind,
                "sha256": sha,
                "linked": i in related,
                "matched": sorted(overlap),
                "other_binding_count": len(names - overlap),
            }
        )
    results.sort(
        key=lambda v: (
            -int(v["linked"]),
            -len(v["matched"]),
            v["other_binding_count"],
            v["id"],
        )
    )
    return [v for k in types for v in [x for x in results if x["format"] == k][:5]]


def extra_columns(g, profile, extras):
    base = [x for x in PROFILES[profile][1:] if x]
    extra = list(dict.fromkeys(x.upper() for x in extras if x.upper() not in base))
    observed = observe(g, PROFILES[profile][0], base + extra)
    if any(not IDENT.fullmatch(x) or not observed["columns"].get(x) for x in extra):
        raise ValueError("Requested additional column lacks direct catalog evidence")
    if not observed["model_count"]:
        raise ValueError("Profile has no matching model in this index")
    if extra and not any(set(extra) <= set(r["matches"]) for r in observed["queries"]):
        # The top ten may omit a lower-ranked exact match.
        by_query = {}
        for item, seq, col in g.execute(
            "select src,seq,b from edge where kind='column' and a=?",
            (observed["table"],),
        ):
            by_query.setdefault((item, seq), set()).add(col)
        match = next(
            ((key, cols) for key, cols in by_query.items() if set(extra) <= cols), None
        )
        if not match:
            raise ValueError(
                "No single source query supports the requested combination"
            )
        observed["queries"].append(
            {
                "model": match[0][0],
                "query": match[0][1],
                "matches": sorted(match[1] & set(base + extra)),
            }
        )
    return extra, observed


def preferred_fields(g, catalog, approval, fields):
    """Import only an approved binding sequence. No markup, macros or expressions."""
    config = json.loads(approval.read_text(encoding="utf-8-sig"))
    record = g.execute(
        "select kind,sha from node where id=?", (config["id"],)
    ).fetchone()
    if (
        not record
        or config.get("permission") != "field-order"
        or record[1] != config.get("sha256")
    ):
        raise ValueError("Reference approval mismatch")
    with ro(catalog) as c:
        data = c.execute(
            "select payload from items where id=?", (config["id"],)
        ).fetchone()
        if not data:
            raise ValueError("Missing reference")
        raw = zlib.decompress(data[0])
    if digest(raw) != record[1]:
        raise ValueError("Reference digest mismatch")
    if record[0] == "rtf":
        names = re.findall(rb"<\?([A-Za-z_]\w*)\?>", raw)
        names = [n.decode("ascii") for n in names]
    elif record[0] == "xls":
        book = xlrd.open_workbook(file_contents=raw, logfile=io.StringIO())
        slots = []
        for name in book.name_obj_list:
            if re.fullmatch(r"XDO_\?[A-Za-z_]\w*\?", name.name):
                tab, r, _, col, _ = name.area2d(clipped=False)
                slots.append((tab.number, r, col, name.name[5:-1]))
        names = [n[-1] for n in sorted(slots)]
    elif record[0] == "xsl":
        names = xml(raw).xpath("//@select")
    else:
        raise ValueError("Unsupported reference type")
    matched = list(dict.fromkeys(n for n in names if n in fields))
    if len(matched) < 2:
        raise ValueError("Require at least two exact field matches")
    return matched + [n for n in fields if n not in matched], {
        "id": config["id"],
        "sha256": record[1],
        "matched": matched,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("graph", type=Path)
    p.add_argument("--table", required=True)
    p.add_argument("--fields", nargs="*", default=[])
    p.add_argument("--all-columns", action="store_true")
    a = p.parse_args()
    with ro(a.graph) as g:
        table = a.table.upper()
        evidence = observe(g, table, a.fields)
        if not a.all_columns:
            evidence.pop("columns")
        evidence["layouts"] = candidates(g, table, a.fields, ["rtf", "xls", "xsl"])
        print(json.dumps(evidence, indent=2))
