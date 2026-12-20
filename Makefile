.PHONY: setup test

setup:
	@test -x .venv/bin/python || uv venv -q -p 3.13 .venv
	uv pip install -q -p .venv/bin/python -e ".[dev]"

test:
	.venv/bin/pytest -q
	.venv/bin/ruff check paperdesk tests scripts
