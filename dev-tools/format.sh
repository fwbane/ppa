#!/bin/sh
# Python code formatting pipeline
set -x
set -e


# Limit length to 80 chars as maximum (PEP8)
uv run ruff format --line-length 79 src

# Sort imports (isort)
uv run ruff check --select I --fix src

# Remove unused modules and variables
uv run ruff check --select F401,F841,C901 --fix src

# Check docstring conventions
uv run ruff check --select D --fix src --ignore D203,D212

# Auto-fix other common issues
uv run ruff check --fix src