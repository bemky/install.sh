#!/bin/zsh
ROOT=${0:A:h}
source "$ROOT/utils.sh" || exit 1
migration verify "$@"
