"""Build a local, provenance-preserving SQLite graph without executing catalog content."""

import argparse
import hashlib
import io
import logging
import posixpath
import re
import sqlite3
import zlib
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

import sqlglot
import xlrd
from build import PROFILES
from lxml import etree as E
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

IDENT = re.compile(r"[A-Z][A-Z0-9_$#]{0,127}")


class ReadOnly(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def ro(path):
    return sqlite3.connect(
        Path(path).resolve().as_uri() + "?mode=ro", uri=True, factory=ReadOnly
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


def xml(raw):
    tree = E.fromstring(
        raw, E.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    )
    if tree.getroottree().docinfo.doctype:
        raise ValueError("doctype")
    return tree


def facts(sql):
    """Only resolve direct base tables within a single SELECT scope."""
    tree = sqlglot.parse_one(sql, read="oracle")
    if not isinstance(tree, exp.Query):
        raise TypeError("Expected a query")
    result = set()
    for scope in traverse_scope(tree):
        if not isinstance(scope.expression, exp.Select):
            continue
        sources = scope.selected_sources
        tables = {}
        for alias, (_, obj) in sources.items():
            if (
                isinstance(obj, exp.Table)
                and not obj.db
                and not obj.catalog
                and isinstance(obj.this, exp.Identifier)
                and not obj.this.args.get("quoted")
            ):
                name = obj.name.upper()
                if IDENT.fullmatch(name) and name != "DUAL":
                    tables[alias.upper()] = name
                    result.add(("reads", name, ""))

        def resolve(col, tables=tables, sources=sources):
            if (
                not isinstance(col, exp.Column)
                or col.db
                or col.catalog
                or col.this.args.get("quoted")
            ):
                return
            table = tables.get(col.table.upper())
            if not col.table and len(sources) == len(tables) == 1:
                table = next(iter(tables.values()))
            if table and IDENT.fullmatch(col.name.upper()):
                return table + "." + col.name.upper()

        for col in scope.columns:
            field = resolve(col)
            if field:
                result.add(("column", *field.split(".")))
        for eq in scope.expression.find_all(exp.EQ):
            if eq.find_ancestor(exp.Select) is not scope.expression:
                continue
            if not eq.find_ancestor(exp.Where, exp.Join):
                continue
            a, b = resolve(eq.left), resolve(eq.right)
            if a and b and a.split(".")[0] != b.split(".")[0]:
                result.add(("equality", *sorted([a, b])))
    return result


def bindings(ext, data):
    if ext == "rtf":
        s = data.decode("latin1")
        return set(re.findall(r"<\?([A-Za-z_]\w*)\?>", s))
    if ext == "xls":
        w = xlrd.open_workbook(
            file_contents=data, on_demand=True, logfile=io.StringIO()
        )
        try:
            return {
                n.name[5:-1]
                for n in w.name_obj_list
                if re.fullmatch(r"XDO_\?[A-Za-z_]\w*\?", n.name)
            }
        finally:
            w.release_resources()
    if ext == "xsl":
        return {
            v for v in xml(data).xpath("//@select") if re.fullmatch(r"[A-Za-z_]\w*", v)
        }
    return set()


def make(src, out):
    with out.open("xb"):
        pass
    c = ro(src)
    g = sqlite3.connect(out)
    g.executescript("""
    create table node(id integer primary key,kind text,sha text);
    create table edge(kind text,src integer,seq integer,a text,b text,unique(kind,src,seq,a,b));
    create index by_source on edge(src,seq);
    create index by_object on edge(kind,a,b);
    create table diagnostic(item integer,seq integer,issue text);
    create table baseline(profile text,object text,field text,role text);
    create table provenance(key text,value text);
    """)
    with src.open("rb") as stream:
        g.execute(
            "insert into provenance values('catalog_index_sha256',?)",
            (hashlib.file_digest(stream, "sha256").hexdigest(),),
        )
    for profile, cols in PROFILES.items():
        for role, col in zip(
            (
                "key",
                "number",
                "business_unit",
                "date",
                "status" if profile == "req" else "currency",
                "amount",
            ),
            cols[1:],
        ):
            if col:
                g.execute(
                    "insert into baseline values(?,?,?,?)",
                    (profile, cols[0], col, role),
                )

    def link(k, id, a, b="", q=-1):
        g.execute(
            "insert or ignore into edge values(?,?,?,?,?)", (k, id, q, str(a), str(b))
        )

    paths = defaultdict(set)
    norm = lambda x: posixpath.normpath(x).casefold()
    for id, path, ext, sha in c.execute(
        "select id,path,ext,sha256 from items where payload is not null"
    ):
        g.execute("insert into node values(?,?,?)", (id, ext, sha))
        paths[norm(posixpath.dirname(path) if ext in ("xdm", "xdo") else path)].add(
            (id, ext)
        )
    logging.getLogger("sqlglot").setLevel(logging.ERROR)
    for id, q, sql in c.execute("select item,seq,sql_text from queries"):
        try:
            for k, a, b in facts(sql):
                link(k, id, a, b, q)
        except (
            sqlglot.errors.SqlglotError,
            ValueError,
            TypeError,
            RecursionError,
        ) as err:
            g.execute(
                "insert into diagnostic values(?,?,?)",
                (id, q, "SQL " + type(err).__name__),
            )
    for id, path, ext, sha, payload in c.execute(
        "select id,path,ext,sha256,payload from items where ext in ('xdo','xls','rtf','xsl')"
    ):
        data = zlib.decompress(payload)
        if digest(data) != sha:
            raise ValueError("Payload mismatch")
        try:
            if ext != "xdo":
                fields = bindings(ext, data)
                if not fields:
                    g.execute(
                        "insert into diagnostic values(?,-1,'No simple bindings')",
                        (id,),
                    )
                for field in fields:
                    link("binds", id, field)
                continue
            report = xml(data)
            for elem in report.xpath(
                '//*[local-name()="dataModel" or local-name()="template"][@url]'
            ):
                model = E.QName(elem).localname == "dataModel"
                url = unquote(elem.get("url"))
                base = posixpath.dirname(path)
                options = (
                    {url, "/shared/" + url.lstrip("/")}
                    if model
                    else {posixpath.join(base, url)}
                )
                if not model and elem.get("locale"):
                    stem, suffix = posixpath.splitext(url)
                    options.add(
                        posixpath.join(base, stem + "_" + elem.get("locale") + suffix)
                    )
                refs = {
                    n
                    for option in options
                    for n, t in paths.get(norm(option), ())
                    if t in (("xdm",) if model else ("rtf", "xls", "xsl", "xlsx"))
                }
                if len(refs) == 1:
                    link("model" if model else "layout", id, next(iter(refs)))
                else:
                    g.execute(
                        "insert into diagnostic values(?,-1,?)",
                        (id, "Unresolved model" if model else "Unresolved layout"),
                    )
        except (
            xlrd.XLRDError,
            E.XMLSyntaxError,
            ValueError,
            OSError,
            IndexError,
        ) as err:
            g.execute(
                "insert into diagnostic values(?,-1,?)",
                (id, "Asset " + type(err).__name__),
            )
    g.commit()
    print(dict(g.execute("select kind,count(*) from edge group by kind")))
    print("Diagnostics", g.execute("select count(*) from diagnostic").fetchone()[0])
    g.close()
    c.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("catalog", type=Path)
    p.add_argument("graph", type=Path)
    a = p.parse_args()
    make(a.catalog, a.graph)
