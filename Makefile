.DEFAULT_GOAL := all
CHECK_DIRS = pp_terminal tests scripts

all: install check test build

clean:
	rm -rf dist __pycache__ *.pyc *.pyo
	git submodule foreach --recursive git reset --hard

install: clean
	uv sync $(ARGS)
	patch -p1 < ./patch_ppxml2db.diff

check:
	uv lock --check
	uv run pylint $(CHECK_DIRS)
	uv run bandit -c bandit.yaml -r $(CHECK_DIRS)
	uv run mypy .

test:
	uv run coverage run --data-file=tests/.coverage -m pytest -n auto tests
	uv run coverage combine --quiet --data-file=tests/.coverage

screenshots:
	uv run python scripts/screenshots.py

test-mutations:
	$(if $(MUTATION_TIME_LIMIT),timeout --signal=INT $(MUTATION_TIME_LIMIT)) uv run mutmut run; status=$$?; uv run mutmut results; [ $$status -eq 124 ] || exit $$status

build: install
	uv build

inspect-mcp:
	cd tests/fixtures/ && npx @modelcontextprotocol/inspector -- uv run pp-terminal --no-cache --config kommer.toml mcp $(ARGS)
