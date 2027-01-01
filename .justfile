set positional-arguments

_default:
    @just --list

[doc('download and verify the FireDict etymonline archive and resolve its version')]
sync *args:
    @bash scripts/sync.sh "$@"

[doc('build etymonline data and/or distribution formats')]
gen *args:
    @bash scripts/gen.sh "$@"

[doc('run static checks and etymonline content checks')]
check:
    @mise exec -- hk check --all
    @uv run scripts/check_etymonline.py
