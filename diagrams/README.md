# Standalone diagrams

These files are compilation wrappers only. Every drawing is defined once in
`report/diagrams/` and included by both the report and standalone wrappers.
There is no separate Graphviz version.

| Wrapper | Single drawing source |
| --- | --- |
| `conceptual.tex` | `report/diagrams/conceptual.tex` |
| `relational.tex` | `report/diagrams/relational.tex` |
| `actors.tex` | `report/diagrams/actors.tex` |

From the project root:

```sh
make diagrams
```

This writes three cropped PDFs to `build/diagrams/`. If Poppler's `pdftocairo`
is installed, matching SVG exports are generated as well. The report scales
these same drawings to fit its pages; their content, fonts and layout are shared.
Edit the files in `report/diagrams/` to update both outputs.
