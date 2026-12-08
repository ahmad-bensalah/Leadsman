#!/usr/bin/env bash
# Reset ImagePullBackOff scenario

set -euo pipefail

NAMESPACE="benchmark"

kubectl delete deployment bad-image-app -n "$NAMESPACE" --ignore-not-found=true
kubectl delete namespace "$NAMESPACE" --ignore-not-found=true --wait=false

echo "ImagePullBackOff scenario reset"
