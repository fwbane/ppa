:: Python code quality pipeline
@echo off

: Check for missing type hints
uv run ruff check --select ANN src

: Run static type checking
uv run mypy src

: Enforce cyclomatic complexity < 10
uv run ruff check --select C901 src