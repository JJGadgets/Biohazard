#!/usr/bin/env bash
# Checks a change against the repo rules that agents break most often.
# Usage: .agents/check.sh           check this branch (committed, staged, unstaged and new files) against origin/main
#        .agents/check.sh labels    list the pod labels that open network paths, with the file that defines each
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

if [[ "${1:-}" == "labels" ]]; then
  # shellcheck disable=SC2016 # the $ in the pattern is a literal YAML substitution
  grep -rlE --include='*.yaml' 'kind: *Cilium(Clusterwide)?NetworkPolicy' kube/deploy \
    | grep -vE '/(archive|ignore)/' \
    | xargs grep -HoE '[a-z0-9-]+\.home\.arpa/[a-z0-9._-]+: *"?[A-Za-z0-9${}_.-]+' \
    | awk -F: '{gsub(/[" ]/, "", $3); print $2 "=" $3 "\t" $1}' \
    | sort -u -t$'\t' -k1,1
  exit 0
fi

mb="$(git merge-base HEAD "${BASE:-origin/main}")"
fail=0
bad() { printf 'FAIL: %s\n  -> %s\n' "$1" "$2"; fail=1; }

# every added line under kube/ as "path<TAB>line"
added="$(
  git diff -U0 "$mb" -- kube | awk '/^\+\+\+ b\//{f=substr($0,7)} /^\+[^+]/{print f "\t" substr($0,2)}'
  git ls-files --others --exclude-standard -- kube | while read -r f; do awk -v f="$f" '{print f "\t" $0}' "$f"; done
)"
new_files="$(git diff --name-only --diff-filter=A "$mb" -- kube; git ls-files --others --exclude-standard -- kube)"

# 1. apps open network paths with pod labels; a policy belongs to the service that others connect to
while IFS= read -r f; do
  bad "$f adds a network policy" "Add a pod label instead: run '.agents/check.sh labels'. If no label covers the path, ask the user before you add a policy."
done < <(awk -F'\t' '$1 ~ /^kube\/deploy\/apps\// && $2 ~ /^kind: *(Cilium)?(Clusterwide)?NetworkPolicy/ {print $1}' <<<"$added" | sort -u)

# 2. postgres clusters, backups and dumps exist only in the cluster template
pg_tpl='^kube/deploy/core/db/pg/clusters/template/'
while IFS= read -r f; do
  bad "$f defines Postgres resources outside the cluster template" "Edit kube/deploy/core/db/pg/clusters/template/ so every cluster gets the change. A cluster's ks.yaml only sets substitutions. See .agents/cnpg.md."
done < <(awk -F'\t' -v t="$pg_tpl" '$1 !~ t && ($2 ~ /^apiVersion: *postgresql\.cnpg\.io/ || $2 ~ /pg_dump/) {print $1}' <<<"$added" | sort -u)
while IFS= read -r f; do
  bad "$f is a new file outside the cluster template" "Put Postgres jobs and resources in kube/deploy/core/db/pg/clusters/template/, not in a new folder or app."
done < <(grep -E '^kube/deploy/core/db/pg/' <<<"$new_files" | grep -vE "$pg_tpl|^kube/deploy/core/db/pg/app/|^kube/deploy/core/db/pg/clusters/[^/]+/(ks|kustomization)\.yaml$" || true)

# 3. dead patterns
while IFS= read -r f; do
  bad "$f copies a dead pattern (Crunchy PGO or .archive/)" "Use the CNPG and active-app patterns only. See .agents/cnpg.md 'Legacy remnants'."
done < <(awk -F'\t' '$2 ~ /crunchydata|\.archive\// {print $1}' <<<"$added" | sort -u)

if [[ "$fail" == 0 ]]; then echo OK; else exit 1; fi
