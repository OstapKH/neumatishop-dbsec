#!/bin/sh
set -eu
cd "$(dirname "$0")/../report"
if command -v latexmk >/dev/null 2>&1; then
    latexmk -pdf -interaction=nonstopmode -halt-on-error main.tex part2.tex
elif command -v tectonic >/dev/null 2>&1; then
    tectonic main.tex
    tectonic part2.tex
else
    printf '%s\n' 'Install latexmk with a TeX distribution, install Tectonic, or upload report/ to Overleaf.' >&2
    exit 1
fi
mkdir -p ../build/report
cp main.pdf part2.pdf ../build/report/
printf '%s\n' 'Reports written to build/report/'
