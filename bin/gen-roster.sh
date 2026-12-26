#!/usr/bin/env bash
# Print the four work types and their routes on demand.

set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
SOURCE_FILE="${ROSTER_SOURCE_FILE:-${ROOT}/shared/specialist-runtime-map.tsv}"
OUTPUT_FILE="${ROSTER_OUTPUT_FILE:-}"
MODE="${1:---stdout}"

usage() {
    cat <<'EOF'
Usage: bin/gen-roster.sh [--write|--check|--stdout]

  --write   Atomically regenerate the file named by ROSTER_OUTPUT_FILE.
  --check   Compare ROSTER_OUTPUT_FILE with the current routes.
  --stdout  Print current routes (default).

ROSTER_SOURCE_FILE may override the default TSV map.
EOF
}

case "$MODE" in
    --write|--check|--stdout) ;;
    -h|--help)
        usage
        exit 0
        ;;
    *)
        usage >&2
        exit 64
        ;;
esac

if [[ "$MODE" != --stdout && -z "$OUTPUT_FILE" ]]; then
    echo "Set ROSTER_OUTPUT_FILE for $MODE" >&2
    exit 64
fi

if [[ ! -f "$SOURCE_FILE" ]]; then
    echo "roster generator: source not found: $SOURCE_FILE" >&2
    exit 66
fi

generate() {
    awk -F '\t' '
        BEGIN {
            lane[1] = 7; lane[2] = 9; lane[3] = 11; lane[4] = 14
            expected = "specialist\tsource_namespace\tcapability_class\tsafety_level\tsafety_tags\ttool_profile\tprimary_lane\tprimary_profile\tbackup_lane\tbackup_profile\tescalate_lane\tescalate_profile\tescalation_policy\treview_lane\treview_profile\tanti_affinity\tthroughput_lane\tthroughput_profile\tthroughput_policy\tfailover_policy\toperator_gate\theightened_risk\trequires_approval\trequired_tools\tpreferred_tools\tnotes\ttags\tversion\toperator_model_consult"
        }

        NR == 1 {
            if ($0 != expected || NF != 29) {
                print "roster generator: unexpected TSV header" > "/dev/stderr"
                failed = 1
            }
            next
        }

        {
            if (NF != 29) {
                printf "roster generator: line %d has %d fields; expected 29\n", NR, NF > "/dev/stderr"
                failed = 1
                next
            }
            for (i = 1; i <= 4; i++) {
                name = $(lane[i])
                if (name !~ /^(codex|claude|gemini|grok)$/ || seen[NR, name]++) {
                    printf "roster generator: line %d has invalid or repeated lane: %s\n", NR, name > "/dev/stderr"
                    failed = 1
                }
            }
            rows[++count] = sprintf("| %s | %s | %s | %s | %s | %s |", $1, $4, $7, $9, $11, $14)
        }

        END {
            if (failed || !count) exit 65
            print "| Work type | Safety | Primary | Backup | Escalation | Review |"
            print "| --- | --- | --- | --- | --- | --- |"
            for (i = 1; i <= count; i++) print rows[i]
        }
    ' "$SOURCE_FILE"
}

case "$MODE" in
    --stdout)
        generate
        ;;
    --check)
        CHECK_FILE="$(mktemp "${TMPDIR:-/tmp}/vibe-roster-check.XXXXXX")"
        trap 'rm -f -- "$CHECK_FILE"' EXIT
        generate > "$CHECK_FILE"
        if [[ ! -f "$OUTPUT_FILE" ]] || ! cmp -s "$CHECK_FILE" "$OUTPUT_FILE"; then
            echo "roster drift: $OUTPUT_FILE does not match $SOURCE_FILE" >&2
            diff -u "$OUTPUT_FILE" "$CHECK_FILE" >&2 || true
            exit 1
        fi
        echo "PASS: $OUTPUT_FILE matches $SOURCE_FILE"
        ;;
    --write)
        OUTPUT_DIR="$(dirname -- "$OUTPUT_FILE")"
        if [[ ! -d "$OUTPUT_DIR" ]]; then
            echo "roster generator: output directory not found: $OUTPUT_DIR" >&2
            exit 66
        fi
        WRITE_FILE="$(mktemp "${OUTPUT_FILE}.tmp.XXXXXX")"
        trap 'rm -f -- "$WRITE_FILE"' EXIT
        generate > "$WRITE_FILE"
        chmod 0644 "$WRITE_FILE"
        sync
        mv -f -- "$WRITE_FILE" "$OUTPUT_FILE"
        trap - EXIT
        echo "generated $OUTPUT_FILE from $SOURCE_FILE"
        ;;
esac
