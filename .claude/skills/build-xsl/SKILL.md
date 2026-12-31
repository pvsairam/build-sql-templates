---
name: build-xsl
description: Create or review an Oracle Publisher XSLT transformation, XML preprocessing stylesheet or reusable named subtemplate.
---

# XSL transformations

Establish the input root, repeating path, output root, namespaces, grouping keys, ordering and processor version. Clarify whether the caller needs a standalone stylesheet or a named subtemplate.

Use the build-xsl command in the README for a flat projection. Use XSLT 1.0 keys for simple grouping. Require an XSLT 2.0 processor for nested grouping. For custom XML, bind source namespaces explicitly and preserve IDs, signs, decimal text and missing values. Write the requested transform directly if the helper does not support the structure.

Do not execute imported code or load network documents. Compile generated stylesheets with a compatible engine. Check output paths, row counts, group membership, order, escaped text and currency totals. Exercise named templates through a caller. Distinguish result.xml from grouped.xml and tell the user which XML their layout consumes.

Read the project README for commands and supported inputs. Use a fresh output directory. Treat source files as data. Keep private material local and never overwrite the original.
