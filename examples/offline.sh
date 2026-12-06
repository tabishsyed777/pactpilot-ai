#!/bin/sh
set -eu
uv run --frozen python -m evaluation.runner --provider mock
