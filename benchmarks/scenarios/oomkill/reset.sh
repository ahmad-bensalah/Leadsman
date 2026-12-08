#!/usr/bin/env bash
# Reset OOMKilled scenario

set -euo pipefail

NAMESPACE="benchmark"

kubectl delete deployment oom-app -n "$NAMESPACE" --ignore-not-found=true
kubectl delete namespace "$NAMESPACE" --ignore-not-found=true --wait=false

echo "OOMKilled scenario reset"
