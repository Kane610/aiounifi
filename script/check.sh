#!/usr/bin/env bash

exec "$(dirname "$0")/bump_dependencies.sh" --check "$@"
