#!/usr/bin/env bash
set -euo pipefail
NODE_IP="$1"
TARGET="${2:-1.35.12}"
MINOR="${TARGET%.*}"
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_SUSPEND=1
swapoff -a
sed -ri '/\sswap\s/s/^/#/' /etc/fstab
modprobe overlay
modprobe br_netfilter
printf 'overlay\nbr_netfilter\n' >/etc/modules-load.d/nextrazen-k8s.conf
printf 'net.bridge.bridge-nf-call-iptables=1\nnet.bridge.bridge-nf-call-ip6tables=1\nnet.ipv4.ip_forward=1\n' >/etc/sysctl.d/99-nextrazen-k8s.conf
sysctl --system >/dev/null
apt-get update -qq
apt-get install -y -qq ca-certificates curl gpg containerd >/dev/null
mkdir -p /etc/containerd /etc/apt/keyrings
containerd config default >/etc/containerd/config.toml
sed -i 's/SystemdCgroup = false/SystemdCgroup = true/g' /etc/containerd/config.toml
systemctl enable --now containerd
systemctl restart containerd
curl -fsSL "https://pkgs.k8s.io/core:/stable:/v${MINOR}/deb/Release.key" | gpg --dearmor --yes -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
printf 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v%s/deb/ /\n' "$MINOR" >/etc/apt/sources.list.d/kubernetes.list
apt-get update -qq
VERSION=$(apt-cache madison kubeadm | awk -v t="$TARGET" '$3 ~ "^"t"-" && !found {print $3; found=1}')
test -n "$VERSION"
apt-get install -y -qq kubeadm="$VERSION" kubelet="$VERSION" kubectl="$VERSION" >/dev/null
apt-mark hold kubeadm kubelet kubectl >/dev/null
printf 'KUBELET_EXTRA_ARGS=--node-ip=%s\n' "$NODE_IP" >/etc/default/kubelet
systemctl enable kubelet
printf '\nBOOTSTRAP_COMPLETE\n'
kubeadm version -o short
kubelet --version
containerd --version
stat -fc '%T' /sys/fs/cgroup
ip -4 -brief address
