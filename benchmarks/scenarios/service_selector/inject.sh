#!/usr/bin/env bash
# Inject Service selector mismatch scenario

set -euo pipefail

NAMESPACE="benchmark"

kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

# Deploy app with label "app: backend"
kubectl apply -n "$NAMESPACE" -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata:
  name: backend
  labels:
    scenario: service-selector
spec:
  replicas: 1
  selector:
    matchLabels:
      app: backend
  template:
    metadata:
      labels:
        app: backend
    spec:
      containers:
      - name: app
        image: nginx:latest
        ports:
        - containerPort: 80
---
apiVersion: v1
kind: Service
metadata:
  name: backend-svc
spec:
  selector:
    app: frontend  # WRONG - should be "backend"
  ports:
  - port: 80
    targetPort: 80
EOF

echo "Service selector mismatch scenario injected in namespace $NAMESPACE"
