.PHONY: diagrams report clean
diagrams:
	./scripts/render-diagrams.sh
report:
	./scripts/build-report.sh
clean:
	rm -rf build
