#!/usr/bin/env bash
# Inject OOMKilled scenario: memory limit too low

set -euo pipefail

NAMESPACE="benchmark"

kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -n "$NAMESPACE" -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata:
  name: oom-app
  labels:
    scenario: oomkill
spec:
  replicas: 1
  selector:
    matchLabels:
      app: oom-app
  template:
    metadata:
      labels:
        app: oom-app
    spec:
      containers:
      - name: app
        image: busybox:latest
        command: ["sh", "-c", "head -c 100M </dev/zero | tail"]
        resources:
          limits:
            memory: "10Mi"
          requests:
            memory: "10Mi"
EOF

echo "OOMKilled scenario injected in namespace $NAMESPACE"
