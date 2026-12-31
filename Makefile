.PHONY: install test lint migrate-check bench demo sbom secret-scan frontend check

PY ?= python
PIP ?= $(PY) -m pip

install:
	$(PIP) install --upgrade pip
	$(PIP) install -e ./backend -e ./sdk pytest pytest-timeout ruff cryptography bandit

test:
	pytest backend/tests -q

lint:
	ruff check backend sdk --select E9,F63,F7,F82,F401,F811,F841 --ignore E402
	bandit -q -r backend/app sdk/aegistrace -ll

migrate-check:
	$(PY) scripts/check_migrations.py

bench:
	$(PY) benchmarks/attackbench/run_attackbench.py
	$(PY) benchmarks/attackbench/run_detection_bench.py
	$(PY) benchmarks/baseline_comparison.py
	$(PY) benchmarks/perf_benchmark.py

demo:
	$(PY) demo/killer_demo.py

sbom:
	$(PY) scripts/generate_sbom.py

secret-scan:
	$(PY) scripts/secret_scan.py

frontend:
	cd frontend && npm ci --no-audit --no-fund && npm run lint && npm run build

check: lint test migrate-check bench secret-scan
