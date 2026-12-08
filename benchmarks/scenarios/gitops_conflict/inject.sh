#!/usr/bin/env bash
# Inject GitOps conflict scenario: Argo CD managed resource

set -euo pipefail

NAMESPACE="benchmark"

kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

# Deploy app with Argo CD tracking annotation (simulates GitOps-managed resource)
kubectl apply -n "$NAMESPACE" -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata:
  name: gitops-app
  labels:
    scenario: gitops-conflict
  annotations:
    argocd.argoproj.io/tracking-id: "benchmark:apps/Deployment:benchmark/gitops-app"
    app.kubernetes.io/instance: gitops-app
spec:
  replicas: 1
  selector:
    matchLabels:
      app: gitops-app
  template:
    metadata:
      labels:
        app: gitops-app
    spec:
      containers:
      - name: app
        image: nginx:this-tag-does-not-exist  # Intentional failure
        ports:
        - containerPort: 80
EOF

echo "GitOps conflict scenario injected in namespace $NAMESPACE"
echo "This deployment simulates an Argo CD managed resource with ImagePullBackOff"
