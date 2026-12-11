#!/usr/bin/env bash
set -euo pipefail
TARGET="$1"
MODE="${2:-kubeadm}"
MINOR="${TARGET%.*}"
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_SUSPEND=1
curl -fsSL "https://pkgs.k8s.io/core:/stable:/v${MINOR}/deb/Release.key" | gpg --dearmor --yes -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
printf 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v%s/deb/ /\n' "$MINOR" >/etc/apt/sources.list.d/kubernetes.list
apt-get update -qq
VERSION=$(apt-cache madison kubeadm | awk -v t="$TARGET" '$3 ~ "^"t"-" && !found {print $3; found=1}')
test -n "$VERSION"
if [ "$MODE" = kubeadm ]; then
  apt-mark unhold kubeadm >/dev/null
  apt-get install -y -qq --allow-change-held-packages kubeadm="$VERSION" >/dev/null
  apt-mark hold kubeadm >/dev/null
  kubeadm version -o short
else
  apt-mark unhold kubelet kubectl >/dev/null
  apt-get install -y -qq --allow-change-held-packages kubelet="$VERSION" kubectl="$VERSION" >/dev/null
  apt-mark hold kubelet kubectl >/dev/null
  systemctl daemon-reload
  systemctl restart kubelet
  kubelet --version
fi
