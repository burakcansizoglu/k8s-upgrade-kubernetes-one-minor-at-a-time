# Kubernetes upgrade: one minor at a time

A real, disposable kubeadm rehearsal on three local QEMU/KVM virtual machines.
The article and evidence distinguish this lab from the author's separate existing
three-node Cilium/OpenEBS cluster, which was inspected read-only and not upgraded.

## The operating problem

"Upgrade to latest" is not one operation. First establish the supported release,
patch the current minor deliberately, verify add-on/API/workload prerequisites,
and rehearse each supported minor hop. A functioning control plane does not prove
DNS, Service traffic, disruption budgets, storage recovery or application behavior.

## Tested design

- 1 control-plane VM and 2 workers; each 2 vCPU, 4 GiB RAM and a 24 GiB sparse disk.
- Official Ubuntu 26.04 cloud image, with its exact tested SHA-256 checked.
- Separate QEMU multicast-backed private network; NAT is for package/image pulls.
- Only localhost SSH forwards are exposed: 22011, 22012 and 22013.
- Private cluster IPs: 10.250.11.11–13. Pod CIDR: 10.244.0.0/16.
- Initial Kubernetes 1.35.12; sequential targets 1.36.8 and 1.37.4.
- Pinned Flannel 0.28.11 on the second NIC (`ens4`), not the separate cluster's Cilium.
- Two Nginx replicas, a ClusterIP Service, DNS/HTTP probes and a PodDisruptionBudget.
- Ansible's built-in `raw` module bootstraps the guests without requiring an
  Ansible-compatible Python interpreter inside the newer guest OS.

The evidence files determine which steps actually succeeded; do not treat these
configuration targets as proof of completion. This is not a production cluster
upgrade, Cilium compatibility qualification, CSI migration or HA control-plane test.

## Prerequisites

Linux/WSL with working `/dev/kvm`, at least 6 free vCPU/12 GiB guest RAM plus host
headroom, approximately 15 GiB free working storage, internet access and
passwordless sudo for the local VM process setup. Use a disposable lab host.
The demonstrated host is Ubuntu 22.04 under WSL2. Its installed tooling is QEMU
6.2 and Ansible core 2.17.14. Other host versions need their own validation.

Install the prerequisites from the configured official Ubuntu repositories:

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends \
  qemu-system-x86 qemu-utils cloud-image-utils openssh-client curl python3 ansible
```

No cloud account is used. Do not copy a production kubeconfig into this lab.

## Run and cleanup

Clone the repository, select the article's pinned commit, and enter `code/`
inside Linux/WSL:

```bash
git clone https://github.com/burakcansizoglu/k8s-upgrade-kubernetes-one-minor-at-a-time.git
cd k8s-upgrade-kubernetes-one-minor-at-a-time
# For the exact tested revision, use the commit linked in the article.
cd code
python3 run_lab.py all
```

The runner downloads the pinned-checksum image, creates only its named lab VMs,
uses Ansible for bootstrap, initializes the cluster, joins workers, deploys the
smoke workload, checks an etcd snapshot/offline restore, demonstrates a PDB block,
samples real HTTP/API availability, upgrades each minor and finally removes its
VMs, disks, seed images and ephemeral SSH material.

On an interrupted run, inspect the owned ledger and run the explicit cleanup:

```bash
python3 run_lab.py cleanup
```

Cleanup verifies the exact state-directory boundary and a VM's name/path before
stopping it. It never uses the author's ordinary kubeconfig. Reusable QEMU host
packages remain installed; no running guests, guest disks, keys or seed images
should remain. An uncatchable host shutdown or process kill still requires the
explicit cleanup on restart. Do not run two copies concurrently on the fixed
localhost ports/private subnet.

## Evidence

The runner writes `../verification/commands.jsonl`, version snapshots,
`availability.tsv`, its summary, the resource ledger and `cleanup.json`.
`evidence.html` is a readable viewer of actual command results, not a cloud or
Kubernetes console. Raw evidence stays local and is not included in the public
repository.

After every kubelet restart, the runner waits until the node reports both the
exact target kubelet version and Ready. It then requires `/readyz`, normal-admin
deployment authorization and application rollout to remain successful for at
least ten seconds before continuing. The retries are bounded at 180 seconds.
`super-admin.conf` is used only for read-only failure diagnostics; it never
replaces the normal-admin application acceptance identity. No RBAC permissions
are changed to pass a gate.

Ephemeral credentials and images live only under
`~/.local/state/nextrazen-k8s-upgrade-20261211` and are removed after the rehearsal.
The published logs redact bootstrap tokens. Inspect output before sharing it.

## What this proves—and its boundary

Read `run-result.json` and the per-stage snapshots for exact versions and outcomes.
A snapshot restored into a separate offline directory does not prove a running
cluster disaster recovery, cross-version etcd restore or supported downgrade.
The one-second availability sampler includes request duration; its observed
requests are not an application SLA or a comparative performance benchmark.
`run-result.json` reports completion of the version hops and checkpoint gates.
It does not assert that every sampled application request succeeded. The tested
run retained two failed application observations; an uninterrupted-service
acceptance contract would fail that run even though the sequential upgrades and
final application checks completed. Review the separate availability summary.

The mutable Ubuntu release URL is guarded by the tested checksum. If it changes,
the runner stops. Review and pin a new image instead of disabling verification.

## Sources and license

- https://kubernetes.io/releases/
- https://kubernetes.io/releases/version-skew-policy/
- https://kubernetes.io/docs/tasks/administer-cluster/kubeadm/kubeadm-upgrade/
- https://cloud-images.ubuntu.com/releases/resolute/release/
- https://github.com/flannel-io/flannel/releases/tag/v0.28.11

Original automation: MIT, copyright 2026 Burak Cansizoglu. The vendored Flannel
manifest remains governed by its upstream Apache-2.0 license; see
`THIRD_PARTY_LICENSES/Flannel-Apache-2.0.txt`.
