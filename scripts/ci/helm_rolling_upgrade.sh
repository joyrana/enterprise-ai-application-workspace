#!/usr/bin/env bash
# Installs the chart on a kind cluster and upgrades it under constant traffic. Fails if any
# request fails. Expects workspace-api:local and workspace-web:local to be built.
set -euo pipefail
cd "$(dirname "$0")/../.."
kind create cluster --name ws --wait 120s
trap 'status=$?; if [[ $status -ne 0 ]]; then kubectl get pods -A; kubectl describe pods -l app.kubernetes.io/instance=ws | tail -60; kubectl logs -l app.kubernetes.io/instance=ws --all-containers --tail=40; fi; kind delete cluster --name ws; exit $status' EXIT
docker pull -q postgres:16-alpine
kind load docker-image --name ws workspace-api:local workspace-web:local postgres:16-alpine
kubectl create configmap init --from-file=10-workspace.sh=deploy/docker/init-database.sh
kubectl apply -f - <<'YAML'
apiVersion: v1
kind: Pod
metadata: { name: postgres, labels: { app: postgres } }
spec:
  containers:
    - name: postgres
      image: postgres:16-alpine
      imagePullPolicy: Never
      env: [{ name: POSTGRES_PASSWORD, value: ci0admin }, { name: APP_DB_PASSWORD, value: ci0app }]
      volumeMounts: [{ name: init, mountPath: /docker-entrypoint-initdb.d }]
      readinessProbe: { tcpSocket: { port: 5432 }, periodSeconds: 2 }
  volumes: [{ name: init, configMap: { name: init } }]
---
apiVersion: v1
kind: Service
metadata: { name: postgres }
spec: { selector: { app: postgres }, ports: [{ port: 5432 }] }
YAML
kubectl wait --for=condition=Ready pod/postgres --timeout=120s
kubectl create secret generic ws-secrets --from-literal=DATABASE_URL=postgresql+psycopg://workspace:ci0app@postgres:5432/workspace
values=(--set existingSecret=ws-secrets --set oidc.issuer=https://login.example.com --set oidc.webClientId=web)
helm install ws deploy/helm/workspace "${values[@]}" --wait --timeout 5m
kubectl run load --image=workspace-api:local --image-pull-policy=Never --restart=Never --command -- python -u -c '
import http.client, pathlib, time
ok = failed = 0
while not pathlib.Path("/tmp/stop").exists():
    for path in ("/", "/api/v1/auth/config"):
        try:
            c = http.client.HTTPConnection("ws-web", 80, timeout=5)
            c.request("GET", path); status = c.getresponse().status; c.close()
        except Exception as e:
            status = repr(e)
        if status == 200: ok += 1
        else: failed += 1; print("FAILED", path, status)
    time.sleep(0.02)
print(f"RESULT ok={ok} failed={failed}")
'
kubectl wait --for=condition=Ready pod/load --timeout=60s
sleep 5
helm upgrade ws deploy/helm/workspace "${values[@]}" --set logLevel=WARNING --wait --timeout 5m # new pods for the API
kubectl rollout restart deployment/ws-web
kubectl rollout status deployment/ws-web --timeout=180s
sleep 12
kubectl exec load -- touch /tmp/stop
kubectl wait --for=jsonpath='{.status.phase}'=Succeeded pod/load --timeout=60s
result="$(kubectl logs load | tail -5)"
echo "$result"
grep -Eq 'RESULT ok=[1-9][0-9]{2,} failed=0$' <<<"$result" || { echo "::error title=rolling upgrade::$result"; exit 1; }
echo "::notice title=rolling upgrade::$(tail -1 <<<"$result")"
