#!/usr/bin/env bash
# Cut a mnemo-client release from master after the release PR merged: test gate → tag → marketplace pin → push,
# then print the per-profile update and verify commands (Mnemo .claude/docs/OPERATIONS.md › Propagate).
#
# The sanctioned way to cut a release: `claude plugin tag` itself has no concept
# of tests, so this wraps it. Catches bugs (like the 2026-07-16 regex-anchor bug,
# which shipped through 3 commits before being caught by manual testing) before
# a release tag exists at all, not just verified after distribution.
#
# The pin commit goes straight to master, by design: it needs the merged commit's sha, which exists only after the
# release PR merged, so it cannot ride in that PR (retro 2026-12-06). It changes only marketplace.json.
# It prints the profile updates instead of running them: they go over SSH, and on 102 as the engineers' users. This
# repo is public: the fleet's hosts and users stay in Mnemo OPERATIONS.md, never here.
# Resumable: a run that stopped after the tag was pushed (pin commit or push failed) picks up at the pin.
#   bash scripts/release.sh [--dry-run]
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"
DRY=""
case "${1:-}" in --dry-run) DRY=1 ;; "") ;; *) echo "usage: scripts/release.sh [--dry-run]" >&2; exit 2 ;; esac

[ "$(git branch --show-current)" = master ] || { echo "release.sh: run it on master (after the PR merged)" >&2; exit 1; }
git fetch -q origin master
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "release.sh: uncommitted changes" >&2; exit 1; }
VERSION=$(python3 -c "import json;print(json.load(open('.claude-plugin/plugin.json'))['version'])")
TAG="mnemo--v$VERSION"
SHA=$(git rev-parse HEAD)
if [ "$SHA" != "$(git rev-parse origin/master)" ]; then
    # resume: the only local commit is this version's pin, whose push failed last run
    if [ "$(git rev-parse HEAD~1)" = "$(git rev-parse origin/master)" ] \
       && git log -1 --format=%s | grep -q "^pin mnemo $VERSION (" \
       && [ "$(git diff --name-only HEAD~1 HEAD)" = .claude-plugin/marketplace.json ]; then
        SHA=$(git rev-parse HEAD~1)
    else
        echo "release.sh: master is not origin/master: pull first" >&2; exit 1
    fi
fi
REMOTE_TAG=$(git ls-remote origin "refs/tags/$TAG^{}" | cut -f1)      # the commit the pushed tag points at
if [ -n "$REMOTE_TAG" ] && [ "$REMOTE_TAG" = "$(git rev-parse HEAD~1)" ] && git log -1 --format=%s | grep -q "^pin mnemo $VERSION ("; then
    echo "== $TAG is already released and pinned: nothing to do ==" ; exit 0
fi
if [ -n "$REMOTE_TAG" ] && [ "$REMOTE_TAG" != "$SHA" ]; then
    echo "release.sh: $TAG already exists on origin at ${REMOTE_TAG:0:12}, not master's ${SHA:0:12}: bump the version" >&2; exit 1
fi
trap 'echo "release.sh: stopped at line $LINENO; fix the cause and rerun it on master: it resumes after the tag" >&2' ERR

if [ -z "$REMOTE_TAG" ]; then                    # a pushed tag already passed the gate
    echo "== running pytest gate =="
    if ! python3 -m pytest tests/ -q; then
        echo "== tests FAILED — refusing to tag =="
        exit 1
    fi
fi

if [ -n "$DRY" ]; then
    echo "== dry run: would tag $TAG at $SHA and pin it in .claude-plugin/marketplace.json =="
    claude plugin tag --dry-run
    exit 0
fi

if [ -n "$REMOTE_TAG" ]; then
    echo "== $TAG already on origin at master: resuming at the pin =="
else
    echo "== tests passed — tagging =="
    claude plugin tag --push
fi

echo "== pinning $TAG ($SHA) =="
python3 - "$TAG" "$SHA" <<'PY'
import json, sys
p = ".claude-plugin/marketplace.json"
d = json.load(open(p))
src = next(x for x in d["plugins"] if x["name"] == "mnemo")["source"]
src["ref"], src["sha"] = sys.argv[1], sys.argv[2]
open(p, "w").write(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
PY
if git diff --quiet -- .claude-plugin/marketplace.json; then
    echo "== already pinned =="
else
    git commit -q -m "pin mnemo $VERSION ($SHA)" .claude-plugin/marketplace.json
fi
git push -q origin master

cat <<EOF
== released $TAG; now on every profile (OPERATIONS.md › Propagate), then verify:
for d in \$HOME/.claude \$HOME/.claude-team; do CLAUDE_CONFIG_DIR=\$d claude plugin marketplace update mnemo-marketplace \\
  && CLAUDE_CONFIG_DIR=\$d claude plugin update mnemo@mnemo-marketplace --scope user; done          # laptop
# every CC VM profile: the same two commands, as each profile's user (Mnemo .claude/docs/OPERATIONS.md › Propagate)
bash ~/.claude/scripts/mnemo-verify-fleet.sh
# hooks load at process start: restart open sessions (claude --resume) to pick up new hooks
EOF
