#!/usr/bin/env bash
# Publish dataform/ as the top of the branch dataform-release, which the GCP Dataform repository reads
# (docs/data/DATAFORM_GCP_SETUP.md, step 8). Dataform needs workflow_settings.yaml at the top of the branch it
# reads, and has no setting for a folder.
#
# One commit per change to dataform/, whose parent is the previous release: every push is a fast-forward,
# never a force push. Nothing is published when dataform/ hasn't changed. Run by the CI job "dataform-release"
# after the tests and the Dataform compile pass on main; it can be run by hand from a clean checkout too.
#
#   scripts/publish_dataform_release.sh            # remote origin, branch dataform-release
#   DATAFORM_RELEASE_REMOTE=x DATAFORM_RELEASE_BRANCH=y scripts/publish_dataform_release.sh
set -euo pipefail

REMOTE="${DATAFORM_RELEASE_REMOTE:-origin}"
BRANCH="${DATAFORM_RELEASE_BRANCH:-dataform-release}"
SOURCE=$(git rev-parse HEAD)
TREE=$(git rev-parse "HEAD:dataform")

# The branch is useless to Dataform without its settings file at the top.
git cat-file -e "$TREE:workflow_settings.yaml"

PARENT=""
if git fetch -q --depth=1 "$REMOTE" "refs/heads/$BRANCH" 2>/dev/null; then
  PARENT=$(git rev-parse FETCH_HEAD)
  if [ "$(git rev-parse "$PARENT^{tree}")" = "$TREE" ]; then
    echo "dataform/ unchanged since the last release ($PARENT): nothing to publish."
    exit 0
  fi
fi

COMMIT=$(git commit-tree "$TREE" ${PARENT:+-p "$PARENT"} \
  -m "dataform/ from main at ${SOURCE:0:12}" -m "Source commit: $SOURCE")
# A plain push: if the branch moved since the fetch, git refuses it instead of overwriting.
git push -q "$REMOTE" "$COMMIT:refs/heads/$BRANCH"
echo "Published $COMMIT to $BRANCH (from $SOURCE)."
