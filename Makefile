.PHONY: sync test lint fmt typecheck serve worker web-install web-test web-build desktop-install desktop-test desktop-dist check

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

desktop-install:
	pnpm --dir desktop install

desktop-test:
	pnpm --dir desktop lint
	pnpm --dir desktop test --run
	pnpm --dir desktop build

desktop-dist:
	python3 scripts/build_desktop.py
