#!/bin/bash
# Morning brief generator — synthesizes everything from earlier nightly phases.
# This is what the operator reads first thing in the morning.

set -uo pipefail

# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"
# shellcheck source=doctor-log-home.sh disable=SC1091
source "${VAULT_ROOT}/bin/doctor-log-home.sh" || exit $?
DATE="${MORNING_BRIEF_DATE:-${DATE:-$(date -u +%Y-%m-%d)}}"
DAY_OF_WEEK="${MORNING_BRIEF_DAY_OF_WEEK:-${DAY_OF_WEEK:-$(LC_ALL=C date -u +%A)}}"
BRIEF="${VAULT_ROOT}/_state/morning-briefs/${DATE}.md"
DAILY_LOG="${VAULT_ROOT}/_state/nightly-failures/${DATE}.log"

mkdir -p "$(dirname "${BRIEF}")"

# This script is the operator-facing reader of run-nightly.sh's phase verdict.
# It must run after every other nightly phase: the latest-run slice below resets
# at the last START marker so a clean same-day retry cannot inherit an earlier
# attempt's failures. If no START exists, absence is loud rather than rendered
# as the same clean status as a run with no findings.
NIGHTLY_STARTED=0
NIGHTLY_FAILED_PHASES=""
NIGHTLY_SKIPPED_PHASES=""
if [[ -f "${DAILY_LOG}" ]]; then
    NIGHTLY_STARTED="$(awk '
        /=== Claude-Vibe-Squad nightly start:/ { seen=1 }
        END { print seen ? 1 : 0 }
    ' "${DAILY_LOG}")"
    NIGHTLY_FAILED_PHASES="$(awk '
        /=== Claude-Vibe-Squad nightly start:/ { failures=""; seen=1; next }
        seen && /=== FAIL  phase:/ {
            phase=$0
            sub(/^.*=== FAIL  phase: /, "", phase)
            sub(/ .*/, "", phase)
            failures=failures (failures ? " " : "") phase
        }
        END { print failures }
    ' "${DAILY_LOG}")"
    NIGHTLY_SKIPPED_PHASES="$(awk '
        /=== Claude-Vibe-Squad nightly start:/ { skipped=""; seen=1; next }
        seen && /=== SKIP  phase:/ {
            phase=$0
            sub(/^.*=== SKIP  phase: /, "", phase)
            sub(/ .*/, "", phase)
            skipped=skipped (skipped ? " " : "") phase
        }
        END { print skipped }
    ' "${DAILY_LOG}")"
fi

# Pull info from earlier phase logs
DOCTOR_SUMMARY="${CHRONO_DOCTOR_LOG_DIR}/${DATE}-summary.json"
DOCTOR_REPORT="${CHRONO_DOCTOR_LOG_DIR}/${DATE}.md"
# Compute simple stats
ISSUES_COUNT=0
WARNINGS_COUNT=0
HEALTHY_COUNT=0
UNKNOWN_COUNT=0
SKIPPED_COUNT=0
DAILY_CHECK_RAN=false
DAILY_CHECK_LIST=""
ISSUES_LIST=""
WARNINGS_LIST=""
UNKNOWNS_LIST=""
SKIPPED_LIST=""
if [[ -f "${DOCTOR_SUMMARY}" ]]; then
    if command -v jq >/dev/null 2>&1; then
        ISSUES_COUNT=$(jq -r '.issue_count // 0' "${DOCTOR_SUMMARY}" 2>/dev/null || echo 0)
        WARNINGS_COUNT=$(jq -r '.warning_count // 0' "${DOCTOR_SUMMARY}" 2>/dev/null || echo 0)
        HEALTHY_COUNT=$(jq -r '.healthy_count // 0' "${DOCTOR_SUMMARY}" 2>/dev/null || echo 0)
        UNKNOWN_COUNT=$(jq -r '.unknown_count // 0' "${DOCTOR_SUMMARY}" 2>/dev/null || echo 0)
        SKIPPED_COUNT=$(jq -r '.skipped_count // 0' "${DOCTOR_SUMMARY}" 2>/dev/null || echo 0)
        DAILY_CHECK_RAN=$(jq -r '.daily_check_ran // false' "${DOCTOR_SUMMARY}" 2>/dev/null || echo false)
        DAILY_CHECK_LIST=$(jq -r '.daily_check[]? | "- " + .' "${DOCTOR_SUMMARY}" 2>/dev/null || echo "")
        ISSUES_LIST=$(jq -r '.issues[]? | "- 🔔 " + .' "${DOCTOR_SUMMARY}" 2>/dev/null || echo "")
        WARNINGS_LIST=$(jq -r '.warnings[]? | "- ⚠️ " + .' "${DOCTOR_SUMMARY}" 2>/dev/null || echo "")
        UNKNOWNS_LIST=$(jq -r '.unknowns[]? | "- ? COULD NOT RUN: " + .' "${DOCTOR_SUMMARY}" 2>/dev/null || echo "")
        SKIPPED_LIST=$(jq -r '.skipped[]? | "- ○ NOT APPLICABLE: " + .' "${DOCTOR_SUMMARY}" 2>/dev/null || echo "")
    fi
fi

# Build the brief
cat > "${BRIEF}" <<EOF
# Daily Brief — ${DAY_OF_WEEK} ${DATE}

EOF

echo "## Nightly automation" >> "${BRIEF}"
if [[ -n "${NIGHTLY_FAILED_PHASES}${NIGHTLY_SKIPPED_PHASES}" ]]; then
    echo "🔴 **NIGHTLY PHASE FAILURE** — the run completed, but maintenance was incomplete." >> "${BRIEF}"
    [[ -n "${NIGHTLY_FAILED_PHASES}" ]] \
        && echo "- Failed phases:${NIGHTLY_FAILED_PHASES}" >> "${BRIEF}"
    [[ -n "${NIGHTLY_SKIPPED_PHASES}" ]] \
        && echo "- Skipped phases:${NIGHTLY_SKIPPED_PHASES}" >> "${BRIEF}"
elif [[ "${NIGHTLY_STARTED}" -eq 1 ]]; then
    echo "🟢 **NIGHTLY CLEAN** — every scheduled maintenance phase ran successfully." >> "${BRIEF}"
else
    echo "🔴 **NIGHTLY NOT RUN** — no nightly start was recorded for ${DATE}." >> "${BRIEF}"
fi
echo "" >> "${BRIEF}"

# Daily check: problems only, worst first (built by doctor --deep, never more than 8 lines).
echo "## Daily check — problems only" >> "${BRIEF}"
if [[ "${DAILY_CHECK_RAN}" != "true" ]]; then
    echo "? The daily check did not run last night (the doctor ran in fast mode or the check failed), so this is not a clean bill." >> "${BRIEF}"
elif [[ -z "${DAILY_CHECK_LIST}" ]]; then
    echo "✓ Nothing to report." >> "${BRIEF}"
else
    echo "${DAILY_CHECK_LIST}" >> "${BRIEF}"
fi
echo "" >> "${BRIEF}"

# Status section
echo "## Status" >> "${BRIEF}"
echo "${HEALTHY_COUNT} pass / ${ISSUES_COUNT} failure / ${UNKNOWN_COUNT} could-not-run / ${SKIPPED_COUNT} not-applicable / ${WARNINGS_COUNT} warnings" >> "${BRIEF}"
if [[ "${ISSUES_COUNT}" -eq 0 ]] && [[ "${WARNINGS_COUNT}" -eq 0 ]] && [[ "${UNKNOWN_COUNT}" -eq 0 ]]; then
    echo "✓ No measured failures or indeterminate checks" >> "${BRIEF}"
else
    echo "" >> "${BRIEF}"
    if [[ -n "${ISSUES_LIST}" ]]; then
        echo "### Issues" >> "${BRIEF}"
        echo "${ISSUES_LIST}" >> "${BRIEF}"
        echo "" >> "${BRIEF}"
    fi
    if [[ -n "${WARNINGS_LIST}" ]]; then
        echo "### Warnings" >> "${BRIEF}"
        echo "${WARNINGS_LIST}" >> "${BRIEF}"
        echo "" >> "${BRIEF}"
    fi
    if [[ -n "${UNKNOWNS_LIST}" ]]; then
        echo "### Could not run — these are not passes" >> "${BRIEF}"
        echo "${UNKNOWNS_LIST}" >> "${BRIEF}"
        echo "" >> "${BRIEF}"
    fi
fi
if [[ -n "${SKIPPED_LIST}" ]]; then
    echo "" >> "${BRIEF}"
    echo "### Not applicable to this install" >> "${BRIEF}"
    echo "${SKIPPED_LIST}" >> "${BRIEF}"
    echo "" >> "${BRIEF}"
fi
if [[ "${ISSUES_COUNT}" -gt 0 ]] || [[ "${WARNINGS_COUNT}" -gt 0 ]] \
   || [[ "${UNKNOWN_COUNT}" -gt 0 ]] || [[ "${SKIPPED_COUNT}" -gt 0 ]]; then
    echo "Full report: [doctor log](<file://${DOCTOR_REPORT}>)" >> "${BRIEF}"
fi
echo "" >> "${BRIEF}"

# Active modes section (read from chrono/current.md or each namespace current.md)
echo "## 🔵 Active modes" >> "${BRIEF}"
active_count=0
for current_file in "${VAULT_ROOT}/chrono/current.md" "${VAULT_ROOT}/departments/"*/current.md; do
    [[ -f "${current_file}" ]] || continue
    # Look for Active Tasks section with non-"None" content (skip the header itself)
    if awk '/^## Active Tasks/{flag=1; next} /^## /{flag=0} flag' "${current_file}" 2>/dev/null \
        | grep -vqiE '^(none|$|---|none yet)' ; then
        rel="${current_file#"${VAULT_ROOT}/"}"
        owner=$(dirname "${rel}" | xargs basename)
        active_count=$((active_count + 1))
        echo "- **${owner}**: see [\`${rel}\`](../../${rel})" >> "${BRIEF}"
    fi
done
if [[ ${active_count} -eq 0 ]]; then
    echo "*(none - all model lanes idle)*" >> "${BRIEF}"
fi
echo "" >> "${BRIEF}"

# The owner's own section, when this install has one. The file prints Markdown and
# stays out of the public tree (tools/export/policy/path-policy.json). It runs as a
# child process, so a fault in it costs one line and never the brief.
PRIVATE_SECTION="${MORNING_BRIEF_PRIVATE_SECTION:-${VAULT_ROOT}/shared/registries/private/morning-brief.sh}"
if [[ -f "${PRIVATE_SECTION}" ]]; then
    if ! VAULT_ROOT="${VAULT_ROOT}" DATE="${DATE}" DAY_OF_WEEK="${DAY_OF_WEEK}" \
        /bin/bash "${PRIVATE_SECTION}" >> "${BRIEF}"; then
        printf '%s\n\n' "- The private section of this brief failed; see the nightly log." >> "${BRIEF}"
    fi
fi

# Suggestions
echo "## Suggestions" >> "${BRIEF}"
echo "- Review status above" >> "${BRIEF}"
echo "- Type 'where are we' for full state summary" >> "${BRIEF}"
echo "" >> "${BRIEF}"

# Footer
cat >> "${BRIEF}" <<EOF
---
*Generated by morning-brief.sh at $(date -u +%FT%TZ)*
EOF

echo "Morning brief: ${BRIEF}"
exit 0
