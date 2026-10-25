# NeumatiShop Database Security Part 1

Part 1 database-design report for the University of Luxembourg, academic year
2026–2027. The scenario is a tyre retailer operating several shops.

The project contains the scenario and PostgreSQL selection, conceptual Chen
model, logical relational design, and actors with their proposed actions.
It contains design documents only, with no database deployment or implementation.

## Report

Upload `report/` to Overleaf and select `main.tex`, or compile locally:

```sh
make report
```

Requirements: a TeX distribution with `latexmk`, or Tectonic. Generated PDFs are
written to `build/report/`. Add team names and student IDs in `report/team.tex`.
The report contains Sections 1 and 2 followed by its references. All pages
remain portrait.

## Diagrams

There is one drawing source for each diagram in `report/diagrams/`:

- `conceptual.tex`: Chen entities, relationship diamonds and identifying attributes.
- `relational.tex`: eleven tables, keys and relationship cardinalities.
- `actors.tex`: four actors with representative actions on database objects.

The report and standalone diagrams use these exact same TikZ files.
The files in `diagrams/` are thin compilation wrappers, not separate drawings.

```sh
make diagrams
```

Cropped PDF exports are written to `build/diagrams/`. Matching SVG exports are
also generated if Poppler's `pdftocairo` is available. See
[the diagram guide](diagrams/README.md). To change a diagram, edit its source
in `report/diagrams/` and rebuild the report and diagrams.

## GitHub and CI

[Personal GitHub setup](docs/github-setup.md) describes publishing under
`OstapKH/neumatishop-dbsec` without changing work-account settings.
GitHub Actions compiles the report and all standalone diagrams on pushes and
pull requests. It does not run a database.

## Files

- `report/`: LaTeX report, cover, blank team rows, logos and shared TikZ drawings.
- `diagrams/`: standalone wrappers that import the shared drawings.
- `scripts/`: local compilation and personal-account publication helpers.
- `.github/workflows/validate.yml`: document compilation checks.

`make clean` removes generated files under `build/`. The university and Cyberus
logos are retained for this coursework report; no rights to those marks are
implied. Original lecture materials are not redistributed.
