#!/bin/sh
set -eu
cd "$(dirname "$0")/../diagrams"
mkdir -p ../build/diagrams
for name in conceptual relational actors; do
    if command -v latexmk >/dev/null 2>&1; then
        latexmk -pdf -interaction=nonstopmode -halt-on-error -outdir=../build/diagrams "$name.tex"
    elif command -v tectonic >/dev/null 2>&1; then
        tectonic --outdir ../build/diagrams "$name.tex"
    else
        printf '%s\n' 'Install a TeX distribution with latexmk, or install Tectonic.' >&2
        exit 1
    fi
    if command -v pdftocairo >/dev/null 2>&1; then
        pdftocairo -svg "../build/diagrams/$name.pdf" "../build/diagrams/$name.svg"
    fi
done
printf '%s\n' 'Standalone diagrams written to build/diagrams/ from the report TikZ sources.'
