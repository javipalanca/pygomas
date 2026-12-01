.PHONY: clean clean-test clean-pyc clean-build docs help
.DEFAULT_GOAL := help

define BROWSER_PYSCRIPT
import os, webbrowser, sys

try:
	from urllib import pathname2url
except:
	from urllib.request import pathname2url

webbrowser.open("file://" + pathname2url(os.path.abspath(sys.argv[1])))
endef
export BROWSER_PYSCRIPT

define PRINT_HELP_PYSCRIPT
import re, sys

for line in sys.stdin:
	match = re.match(r'^([a-zA-Z_-]+):.*?## (.*)$$', line)
	if match:
		target, help = match.groups()
		print("%-20s %s" % (target, help))
endef
export PRINT_HELP_PYSCRIPT

BROWSER := uv run python -c "$$BROWSER_PYSCRIPT"

help:
	@python -c "$$PRINT_HELP_PYSCRIPT" < $(MAKEFILE_LIST)

clean: clean-build clean-pyc clean-test ## remove all build, test, coverage and Python artifacts

clean-build: ## remove build artifacts
	rm -fr build/
	rm -fr dist/
	rm -fr .eggs/
	find . -name '*.egg-info' -exec rm -fr {} +
	find . -name '*.egg' -exec rm -f {} +

clean-pyc: ## remove Python file artifacts
	find . -name '*.pyc' -exec rm -f {} +
	find . -name '*.pyo' -exec rm -f {} +
	find . -name '*~' -exec rm -f {} +
	find . -name '__pycache__' -exec rm -fr {} +

clean-test: ## remove test and coverage artifacts
	rm -f .coverage
	rm -fr htmlcov/
	rm -fr .pytest_cache

sync: ## create/update .venv with runtime + dev dependencies (uv)
	uv sync

lint: ## check style with ruff
	uv run ruff check pygomas tests

test: ## run unit tests
	uv run pytest

test-integration: ## play a real game with an embedded XMPP server
	uv run pytest -m integration

test-all: ## run unit tests on every supported Python version
	for v in 3.10 3.11 3.12 3.13; do uv run --python $$v pytest || exit 1; done

coverage: ## check code coverage quickly with the default Python
	uv run coverage run -m pytest
	uv run coverage report -m
	uv run coverage html
	$(BROWSER) htmlcov/index.html

docs: ## generate Sphinx HTML documentation, including API docs
	rm -f docs/pygomas.rst
	rm -f docs/modules.rst
	uv run --group docs sphinx-apidoc -o docs/ pygomas
	$(MAKE) -C docs clean SPHINXBUILD="uv run --group docs sphinx-build"
	$(MAKE) -C docs html SPHINXBUILD="uv run --group docs sphinx-build"
	$(BROWSER) docs/_build/html/index.html

release: dist ## package and upload a release
	uv publish

dist: clean ## builds source and wheel package
	uv build
	ls -l dist

install: clean ## install the package as a uv tool (pygomas + spade commands)
	uv tool install . --with-executables-from spade
