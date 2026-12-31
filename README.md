# Oracle Fusion SQL and report templates

Five skills for Codex and Claude Code. Use them to write a BI Publisher query or turn sample XML into a Word, Excel or XSL template.

| Task | Codex | Claude Code |
| --- | --- | --- |
| Write or review SQL | `$build-sql` | `/build-sql` |
| Create a Word template | `$build-rtf` | `/build-rtf` |
| Create an Excel template | `$build-xls` | `/build-xls` |
| Transform XML | `$build-xsl` | `/build-xsl` |
| Build a report | `$build-report` | `/build-report` |

## Choose a join style

New SQL uses traditional Oracle joins by default. Tables appear together in FROM, join conditions go in WHERE and (+) marks the optional side. This applies to build-sql and build-report.

~~~text
$build-sql List AP invoices with their invoice lines.
/build-sql List AP invoices with their invoice lines using ANSI joins.
~~~

Ask for old style or legacy joins to select the default explicitly. New style means ANSI. For scripted builds, use `--join-style legacy` or `--join-style ansi`. The flag takes precedence over the request text, then the report specification (`"join_style": "ansi"`).

## Get started

Open the repository root in a new session. Keep `.agents`, `.claude` and `.ofrs` together. You can ask for SQL directly.

```text
/build-sql Write an AP invoice register with one row per invoice.
Filter by business unit and invoice date. Include a check for duplicate invoices.
```

For file generation, set up the local tools. The commands below use PowerShell and Python 3.14 on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r .ofrs/requirements.txt
```

Try the included example. It uses fictional invoices and separates currencies.

```text
$build-report Use examples/invoices.json. Create the RTF, Excel and XSL files.
Check the totals by currency.
```

You can also run the file writers directly. Choose a new folder for each run.

```powershell
python .ofrs/scripts/build.py build-sql --profile ap --out project/ap/01
python .ofrs/scripts/build.py build-report --spec examples/invoices.json --out project/invoices/01
```

For one layout, replace `build-report` with `build-rtf`, `build-xls` or `build-xsl`. Copy [the example](examples/invoices.json) and change the XML and mapping paths relative to the specification. The helper accepts one repeating group under the root with up to 12 scalar fields. Use a redacted sample. The local output folder can contain a copy of the input.

For grouped layouts, apply `group.xsl` before rendering. Use `grouped.xml` to preview the sample. The separate `transform.xsl` produces a flat projection. Excel templates use binary XLS. Recalculate formulas in Excel before sign-off.

## SQL checks

Header profiles are `ap`, `ar`, `po`, `req`, `payment` and `receipt`. Detail and snapshot profiles are `ap-lines`, `ar-lines`, `po-lines`, `gl-journal`, `fa-book`, `ce-lines`, `projects`, `scm-material` and `hcm-assignment`.

Check the row key, date rules and parameter types in the generated files. [Table references](.ofrs/knowledge/objects.json) span several Oracle releases. Confirm them against your environment. A business unit filter alone does not enforce access. Review the dataset and parameter access with your Fusion administrator before deployment.

If you already have a private metadata graph in the format used by this project, add `--graph PATH` to compare the SQL with local report patterns. Keep that file outside the repository. A match shows prior use. It cannot establish a correct join or grant access.

## Testing

Run `python -m unittest discover -s tests -v`. For local rendering, set `OFRS_JLIB` to the trusted Template Builder for Word `jlib` directory and make Java available. Add `--lib "$env:OFRS_JLIB"` to a build for previews. The tests use synthetic data. No command connects to Fusion.

See Oracle's guides to [SQL datasets](https://docs.oracle.com/en/middleware/bi/analytics-server/design-publish/best-practices-sql-datasets.html), [Publisher layouts](https://docs.oracle.com/en/cloud/saas/otbi/otbi-pub-design/), [Excel mappings](https://docs.oracle.com/en/cloud/saas/otbi/otbi-pub-design/understand-excel-template.html).
