.PHONY: sync test lint fmt typecheck serve worker web-install web-test web-build check

sync:
	uv sync

test:
	uv run pytest -q

lint:
	uv run ruff check

fmt:
	uv run ruff format

typecheck:
	uv run mypy src

serve:
	uv run vidtrans serve

worker:
	uv run vidtrans worker

check:
	uv run vidtrans check

web-install:
	pnpm --dir web install

web-test:
	pnpm --dir web test --run

web-build:
	pnpm --dir web build
