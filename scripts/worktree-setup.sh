#!/usr/bin/env bash
# Prepare a git worktree of this repo to run checks: link the main checkout's
# untracked api/venv and app/node_modules into it.
# Usage: scripts/worktree-setup.sh [base-branch]
#   With base-branch, also fails unless HEAD contains that branch's tip.
set -euo pipefail

here="$(git rev-parse --show-toplevel)"
main="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"

if [ "$here" = "$main" ]; then
  echo "Already in the main checkout ($main); nothing to link."
else
  for dep in api/venv app/node_modules; do
    if [ -e "$here/$dep" ]; then
      echo "$dep already present"
    elif [ -e "$main/$dep" ]; then
      ln -s "$main/$dep" "$here/$dep"
      echo "linked $dep -> $main/$dep"
    else
      echo "missing $main/$dep; set it up in the main checkout first" >&2
      exit 1
    fi
  done
fi

if [ $# -ge 1 ]; then
  if git merge-base --is-ancestor "$1" HEAD; then
    echo "HEAD is based on $1"
  else
    echo "HEAD is NOT based on $1; run: git reset --hard $1" >&2
    exit 1
  fi
fi
