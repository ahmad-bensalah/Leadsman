#!/usr/bin/env bash
# Inject ImagePullBackOff scenario: bad image tag

set -euo pipefail

NAMESPACE="benchmark"

# Create namespace if it doesn't exist
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

# Deploy workload with bad image tag
kubectl apply -n "$NAMESPACE" -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata:
  name: bad-image-app
  labels:
    scenario: imagepullbackoff
spec:
  replicas: 1
  selector:
    matchLabels:
      app: bad-image-app
  template:
    metadata:
      labels:
        app: bad-image-app
    spec:
      containers:
      - name: app
        image: nginx:this-tag-does-not-exist
        ports:
        - containerPort: 80
EOF

echo "ImagePullBackOff scenario injected in namespace $NAMESPACE"
