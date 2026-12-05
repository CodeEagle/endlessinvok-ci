#!/usr/bin/env bash
set -euo pipefail

# 触发 CodeEagle/endlessinvok-ci 公开 CI/发布流水线
# 用法:
#   ./scripts/trigger_ci.sh ci [ref] [sha]
#   ./scripts/trigger_ci.sh qa [ref] [sha]
#   ./scripts/trigger_ci.sh release [ref] [sha] [release_tag]

CI_REPO="CodeEagle/endlessinvok-ci"
MODE="${1:-ci}"
REF="${2:-main}"
SHA="${3:-}"
TAG="${4:-}"

case "$MODE" in
  ci)
    if [[ -n "$SHA" ]]; then
      gh workflow run ci.yml --repo "$CI_REPO" -f source_ref="$REF" -f source_sha="$SHA"
    else
      gh workflow run ci.yml --repo "$CI_REPO" -f source_ref="$REF"
    fi
    ;;
  qa)
    if [[ -n "$SHA" ]]; then
      gh workflow run synthesis-qa.yml --repo "$CI_REPO" -f source_ref="$REF" -f source_sha="$SHA"
    else
      gh workflow run synthesis-qa.yml --repo "$CI_REPO" -f source_ref="$REF"
    fi
    ;;
  release)
    args=(-f source_ref="$REF")
    [[ -n "$SHA" ]] && args+=(-f source_sha="$SHA")
    [[ -n "$TAG" ]] && args+=(-f release_tag="$TAG")
    gh workflow run release-mobile.yml --repo "$CI_REPO" "${args[@]}"
    ;;
  *)
    echo "Usage: $0 {ci|qa|release} [source_ref] [source_sha] [release_tag]" >&2
    exit 1
    ;;
esac
