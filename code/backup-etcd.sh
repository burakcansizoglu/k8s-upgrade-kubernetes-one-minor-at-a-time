#!/usr/bin/env bash
set -euo pipefail
# Execute only inside the disposable nx-upg-cp guest as root.
test "$(hostname)" = nx-upg-cp
export KUBECONFIG=/etc/kubernetes/admin.conf
POD=etcd-nx-upg-cp
SNAPSHOT=/var/lib/etcd/nextrazen-before-minor.db
kubectl -n kube-system exec "$POD" -- etcdctl \
  --endpoints=https://127.0.0.1:2379 \
  --cacert=/etc/kubernetes/pki/etcd/ca.crt \
  --cert=/etc/kubernetes/pki/etcd/server.crt \
  --key=/etc/kubernetes/pki/etcd/server.key \
  snapshot save "$SNAPSHOT"
kubectl -n kube-system exec "$POD" -- etcdutl snapshot status "$SNAPSHOT" --write-out=json
kubectl -n kube-system exec "$POD" -- etcdutl snapshot restore "$SNAPSHOT" \
  --data-dir=/var/lib/etcd/nextrazen-offline-restore-check \
  --name=offline-check \
  --initial-cluster=offline-check=https://127.0.0.1:2380 \
  --initial-advertise-peer-urls=https://127.0.0.1:2380
printf 'OFFLINE_SNAPSHOT_RESTORE_COMPLETED\n'
printf 'This checks an offline restore into a separate directory; it does not prove a running-cluster disaster recovery or a Kubernetes version downgrade.\n'
