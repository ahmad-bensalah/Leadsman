#!/usr/bin/env bash
# Reset CrashLoopBackOff scenario

set -euo pipefail

NAMESPACE="benchmark"

kubectl delete deployment crashloop-app -n "$NAMESPACE" --ignore-not-found=true
kubectl delete namespace "$NAMESPACE" --ignore-not-found=true --wait=false

echo "CrashLoopBackOff scenario reset"
