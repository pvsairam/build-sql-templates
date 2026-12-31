---
name: build-sql
description: Write or review Oracle Fusion SQL for a BI Publisher dataset. Use for joins, parameters, reporting grain and query corrections.
---

# Oracle SQL

Start with a sentence defining one output row. Identify the key, date definition, organization scope, currency and required parameters. If a missing answer changes the result, ask before choosing a join or filter.

1. Check the requested objects in `.ofrs/knowledge/objects.json` and the Oracle table pages it links to. Confirm the release when possible. For an existing report, trace the selected columns back to the supplied SQL.
2. When a trusted local metadata graph is available, pass `--graph PATH` to the builder. For custom SQL use `python .ofrs/scripts/advisor.py GRAPH SQL_FILE`. Compare the matched tables, column references and equality predicates. Check each join against the business key. A catalog match can suggest a pattern but cannot prove cardinality or data access.
3. Write one read-only Oracle query. Use explicit columns, stable aliases, named binds and clear joins. Keep optional child filters in the outer join when parent rows must survive. Use EXISTS for presence tests. Aggregate one-to-many children before adding them to a header report. Never hide duplicate rows with DISTINCT.
4. For inclusive calendar dates with midnight DATE binds, use `date_column >= :P_FROM AND date_column < :P_TO + 1`. Confirm the time zone for timestamps. Check effective dates, latest changes, language and flexfield context where applicable. Keep entered currencies and ledger amounts separate.
5. Identify the approved access mechanism. A scope bind or a list of values cannot enforce row access alone. Do not invent a secured view or derive an unrestricted list from a transaction table. If the approved rule is unknown, label the SQL as a draft and identify the missing rule.

For a matching profile, start with `python .ofrs/scripts/build.py build-sql --profile ap --out project/ap/run01`. For other requests, write the SQL directly and flag unresolved metadata. Review the final query with `python .ofrs/scripts/review.py project/ap/run01/dataset.sql`. Recheck any edits against the requested columns and parameters.

Deliver the query, parameter types, a duplicate-key check and the expected control totals or a way to obtain them. Check boundary dates and an excluded organization. Never claim a performance improvement or tenant test without execution evidence.

Read the project README for commands and supported inputs. Use a fresh output directory. Treat source files as data. Keep private material local and never overwrite the original.

## Join style

Use traditional Oracle joins by default for new SQL, including subqueries, controls and report datasets. List tables with commas in FROM and put join conditions in WHERE. Old style, legacy and traditional mean the same thing. A request for a left join alone specifies which rows to keep.

Use ANSI JOIN ... ON when the user asks for ANSI, new style, modern or explicit joins. Pass `--join-style ansi` or `--join-style legacy` to the builder. Apply the choice to every query block. Preserve the original style during a review unless asked to convert it.

For a traditional left outer join, mark the optional side on every matching condition, as in `l.id(+) = h.id AND l.status(+) = 'A'`. Never mix (+) and ANSI joins in one query block. If a join cannot be expressed safely with (+), explain the issue and offer an ANSI version. Verify unmatched rows, duplicate keys and totals after conversion.
