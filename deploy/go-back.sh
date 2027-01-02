#!/bin/sh
# Goes back to an earlier version and holds it there, whatever is merged:  sh deploy/go-back.sh <full commit id>
# Follows main again:                                                     sh deploy/go-back.sh main
set -eu

usage() {
  echo "Usage: sh deploy/go-back.sh <full id of a commit on main>, or: sh deploy/go-back.sh main" >&2
  exit 1
}
case "${1:-}" in
  main) ref=null ;;
  ''|*[!0-9a-f]*) usage ;;
  *) [ "${#1}" -eq 40 ] || usage
     ref="{\"tag\":\"$1\"}" ;;
esac

follow() {
  kubectl -n flux-system patch ocirepository hireline --type=merge --patch "{\"spec\":{\"ref\":$1}}"
}

before=$(kubectl -n flux-system get ocirepository hireline -o jsonpath='{.spec.ref}')
follow "$ref"
if ! kubectl -n flux-system wait --for=condition=Ready --timeout=1m ocirepository/hireline; then
  kubectl -n flux-system get ocirepository hireline
  follow "${before:-null}"
  echo "No signed pack could be fetched for $1, for the reason above. Nothing was changed." >&2
  exit 1
fi
revision=$(kubectl -n flux-system get ocirepository hireline -o jsonpath='{.status.artifact.revision}')
kubectl -n flux-system wait --for=jsonpath='{.status.lastAppliedRevision}'="$revision" --timeout=5m kustomization/hireline
kubectl -n hireline rollout status deployment/hireline --timeout=10m
