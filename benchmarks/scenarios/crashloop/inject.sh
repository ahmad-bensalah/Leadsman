#!/usr/bin/env bash
# Inject CrashLoopBackOff scenario: broken command

set -euo pipefail

NAMESPACE="benchmark"

kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -n "$NAMESPACE" -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata:
  name: crashloop-app
  labels:
    scenario: crashloop
spec:
  replicas: 1
  selector:
    matchLabels:
      app: crashloop-app
  template:
    metadata:
      labels:
        app: crashloop-app
    spec:
      containers:
      - name: app
        image: busybox:latest
        command: ["sh", "-c", "echo 'Crashing immediately' && exit 1"]
EOF

echo "CrashLoopBackOff scenario injected in namespace $NAMESPACE"
