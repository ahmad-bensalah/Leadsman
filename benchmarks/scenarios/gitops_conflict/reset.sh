#!/usr/bin/env bash
# Reset GitOps conflict scenario

set -euo pipefail

NAMESPACE="benchmark"

kubectl delete deployment gitops-app -n "$NAMESPACE" --ignore-not-found=true
kubectl delete namespace "$NAMESPACE" --ignore-not-found=true --wait=false

echo "GitOps conflict scenario reset"
