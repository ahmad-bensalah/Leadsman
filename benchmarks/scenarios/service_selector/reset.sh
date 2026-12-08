#!/usr/bin/env bash
# Reset Service selector scenario

set -euo pipefail

NAMESPACE="benchmark"

kubectl delete service backend-svc -n "$NAMESPACE" --ignore-not-found=true
kubectl delete deployment backend -n "$NAMESPACE" --ignore-not-found=true
kubectl delete namespace "$NAMESPACE" --ignore-not-found=true --wait=false

echo "Service selector scenario reset"
