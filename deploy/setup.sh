#!/bin/sh
# Makes a server that already runs deploy/ fetch each merged version by itself. Run it on the server, from a copy of this
# repo: sh deploy/setup.sh. Running it again is safe: the data, the password and a version held by go-back.sh stay.
set -eu
cd "$(dirname "$0")"

if ! kubectl -n hireline get secret/hireline-db deployment/hireline >/dev/null; then
  echo 'Start HireLine on this server first: README, "Run it on a k3s server".' >&2
  exit 1
fi

# The server's own address stays here, in the settings "hireline". Earlier versions of deploy/ kept it under another name.
if ! kubectl -n hireline get configmap hireline >/dev/null 2>&1; then
  settings=$(kubectl -n hireline get deployment hireline \
    -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}')
  address=$(kubectl -n hireline get configmap "$settings" -o jsonpath='{.data.PUBLIC_BASE_URL}')
  case "$address" in
    ''|*'<'*)
      echo "This server's address is missing (found: '$address'). Set it, then run this again:" >&2
      echo "  kubectl -n hireline create configmap hireline --from-literal=PUBLIC_BASE_URL=https://<its address>" >&2
      exit 1 ;;
  esac
  kubectl -n hireline create configmap hireline --from-literal=PUBLIC_BASE_URL="$address"
fi

kubectl apply -k flux
kubectl wait --for=condition=Established --timeout=1m \
  crd/ocirepositories.source.toolkit.fluxcd.io crd/kustomizations.kustomize.toolkit.fluxcd.io
kubectl -n flux-system rollout status deployment/source-controller --timeout=5m
kubectl -n flux-system rollout status deployment/kustomize-controller --timeout=5m
kubectl apply -f flux/follow.yaml

if ! kubectl -n flux-system wait --for=condition=Ready --timeout=5m ocirepository/hireline kustomization/hireline; then
  kubectl -n flux-system get ocirepository,kustomization
  echo "Flux is set up but has not put a version in place yet, for the reason above. It tries again every 5 minutes." >&2
  exit 1
fi
kubectl -n hireline rollout status deployment/hireline --timeout=10m
