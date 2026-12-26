#!/usr/bin/env bash
# Keep paid-provider API keys out of the squad's tmux global environment.
#
# Why: a tmux server copies its starting environment into `global-environment`,
# and every NEW pane's shell inherits it. The coordinator launch (vs-welcome.sh,
# MEDIA_AUTH_PREFIX) and the board supervisor already strip these keys at their
# own boundary, but a hand-started `claude` in any new pane (the hand relaunch
# the operator does) would still inherit ANTHROPIC_API_KEY and bill the API
# instead of the subscription. Removing the names here closes that path.
#
# OPENAI_API_KEY is deliberately NOT touched: the media plugins in the Chrono
# pane need it. A project's own key, such as MYPROJECT_ANTHROPIC_KEY, is a
# different name, used on purpose, and stays too.
#
# Usage:
#   scrub-tmux-provider-env.sh           remove the names from the global env
#   scrub-tmux-provider-env.sh --check   print the names still present; exit 1 if any
# Only variable NAMES are printed, never values.
# VS_TMUX_SOCKET=<label> selects a private tmux server (tests); default is ambient.
set -u

NAMES=(ANTHROPIC_API_KEY GEMINI_API_KEY GOOGLE_API_KEY)
mode="${1:-scrub}"

tmux_cmd=(tmux)
if [[ -n "${VS_TMUX_SOCKET:-}" ]]; then
    tmux_cmd=(tmux -L "${VS_TMUX_SOCKET}")
fi

# No server, or no tmux: nothing is exposed and nothing can be scrubbed.
command -v tmux >/dev/null 2>&1 || exit 0
global_env="$("${tmux_cmd[@]}" show-environment -g 2>/dev/null)" || exit 0

present=()
for name in "${NAMES[@]}"; do
    # A set variable shows as NAME=value; an unset marker shows as -NAME.
    if printf '%s\n' "${global_env}" | grep -q "^${name}="; then
        present+=("${name}")
    fi
done

case "${mode}" in
    --check)
        if ((${#present[@]})); then
            printf '%s\n' "${present[@]}"
            exit 1
        fi
        exit 0
        ;;
    scrub)
        for name in "${present[@]+"${present[@]}"}"; do
            [[ -n "${name}" ]] || continue
            "${tmux_cmd[@]}" set-environment -g -u "${name}" 2>/dev/null || true
            printf 'scrubbed %s from the tmux global environment\n' "${name}"
        done
        exit 0
        ;;
    *)
        echo "usage: $0 [--check]" >&2
        exit 2
        ;;
esac
