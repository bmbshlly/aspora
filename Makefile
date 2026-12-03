PYTHON ?= .venv/bin/python

.PHONY: check lint typecheck security django-check migration-check test fix

check:
	@status=0; \
	for target in lint typecheck security django-check migration-check test; do \
		echo "== $$target =="; \
		$(MAKE) --no-print-directory $$target || status=1; \
	done; \
	exit $$status

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .

typecheck:
	$(PYTHON) -m mypy

security:
	$(PYTHON) -m bandit -q -r api config -x api/tests.py,api/migrations

django-check:
	$(PYTHON) manage.py check

migration-check:
	$(PYTHON) manage.py makemigrations --check --dry-run
	$(PYTHON) manage.py migrate --check
	$(PYTHON) manage.py lintmigrations --warnings-as-errors --ignore-initial-migrations

test:
	$(PYTHON) manage.py test

fix:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m ruff format .
