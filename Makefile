.PHONY: setup up down logs psql test test-offline test-fresh diagrams report clean
setup:
	./scripts/setup.sh
up: setup
	docker compose up --build -d --wait --wait-timeout 120
down:
	docker compose down
logs:
	docker compose logs -f db
psql:
	docker compose exec db sh -c 'exec psql -X -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'
test-offline:
	python3 -m unittest discover -s tests -p 'test_*.py'
test:
	./tests/run_all.sh
test-fresh:
	./scripts/test-fresh.sh
diagrams:
	./scripts/render-diagrams.sh
report:
	./scripts/build-report.sh
clean:
	rm -rf build
