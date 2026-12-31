"""Validate reusable, data-only report specifications before generating artifacts."""

import json
from pathlib import Path

from jsonschema import validate


def read(path):
    spec = json.loads(path.read_text(encoding="utf-8-sig"))
    validate(
        spec,
        json.loads(
            (
                Path(__file__).resolve().parents[1] / "schemas/report.schema.json"
            ).read_text()
        ),
    )
    return spec


def configure(args):
    spec = read(args.spec) if args.spec else {}
    for k in ["profile", "split", "numeric", "version", "xml", "mapping"]:
        if getattr(args, k) is None and k in spec:
            value = spec[k]
            setattr(
                args,
                k,
                (args.spec.parent / value).resolve()
                if k in ("xml", "mapping")
                else value,
            )
    args.version = args.version or "1.0"
    args.numeric = args.numeric or []
    args.config = {
        k: v
        for k, v in spec.items()
        if k not in ("profile", "split", "numeric", "version", "xml", "mapping")
    }
    if "logo" in args.config:
        logo = Path(args.config["logo"])
        if logo.is_absolute() or ".." in logo.parts:
            raise ValueError("Logo must be beside or beneath specification")
        resolved = (args.spec.parent / logo).resolve()
        if not resolved.is_relative_to(args.spec.parent.resolve()):
            raise ValueError("Logo outside job")
        args.config["logo"] = str(resolved)
    del args.spec


def style(config, fields, split, numeric, version):
    if not set(config.get("labels", {})) <= set(fields):
        raise ValueError("Label outside projection")
    if config.get("total") and len(fields) < 2:
        raise ValueError("A separate amount column is required")
    sub = config.get("subgroup")
    if sub and (
        version != "2.0"
        or not split
        or sub == split
        or sub not in fields
        or sub in numeric
    ):
        raise ValueError("Nested sections need XSLT 2.0 and distinct text keys")
    if "total" in config and (
        config["total"] not in numeric
        or split not in ("CCY", "CURRENCY_CODE", "INVOICE_CURRENCY_CODE")
    ):
        raise ValueError("Totals need a numeric measure and currency split")
    if config.get("accent"):
        rgb = bytes.fromhex(config["accent"])
        if sum(a * b for a, b in zip(rgb, (0.21, 0.72, 0.07))) > 140:
            raise ValueError("Choose a darker accent for white headers")
