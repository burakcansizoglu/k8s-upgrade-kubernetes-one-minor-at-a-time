# Rehearse Kubernetes upgrades one minor at a time

A disposable three-VM kubeadm lab. The tested path is 1.35.12 → 1.36.8 → 1.37.4 with disruption-budget, etcd snapshot, normal-admin, DNS and application gates.

[Nextrazen walkthrough · How we planned the Kubernetes upgrade and tracked application availability](https://www.nextrazen.com/blog/kubernetes-upgrades-stay-supported-and-protect-application-availability)

## Architecture and operating flow

![Lab architecture and verification boundaries](drawings/architecture-animated.webp)

[Static diagram](drawings/architecture-static.png) · [Animated SVG](drawings/architecture-animated.svg)

## Observed result

The completed rehearsal recorded 738/740 successful application requests and 587/740 successful API probes. The two application timeouts remain part of the result; this is not a zero-downtime claim. All lab VMs, disks, keys and SSH ports were removed.

## Reproduce

Read the [prerequisites, exact scope and cleanup instructions](code/README.md) before running.

```bash
python3 code/run_lab.py all
# Explicit recovery cleanup after an interruption:
python3 code/run_lab.py cleanup
```

The runner records its observations and ownership ledger under `verification/`. Use a disposable authorized lab environment and preserve the explicit cleanup boundary.

Original automation: MIT, copyright 2026 Burak Cansizoglu. The bundled Flannel manifest retains its upstream Apache-2.0 license in code/THIRD_PARTY_LICENSES/.
