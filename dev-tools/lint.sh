#!/bin/sh
# Python code quality pipeline
set -x
set -e

# Full lint pass
uv run ruff check src tests

# Verify formatting
uv run ruff format --check src tests

# Run static type checking
uv run mypy src