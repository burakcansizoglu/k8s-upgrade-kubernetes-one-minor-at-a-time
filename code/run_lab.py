#!/usr/bin/env python3
"""Disposable three-VM kubeadm upgrade rehearsal. Never uses the user's kubeconfig.

Run inside Linux/WSL with QEMU/KVM, cloud-localds, curl and passwordless sudo.
Guest keys and disks stay in ~/.local/state, never in the published evidence.
"""
from __future__ import annotations
import argparse, concurrent.futures, datetime as dt, hashlib, json, os, pathlib, re, shlex, signal, subprocess, time

HERE=pathlib.Path(__file__).resolve().parent
POST=HERE.parent
STATE=pathlib.Path.home()/'.local/state/nextrazen-k8s-upgrade-20261211'
EVIDENCE=POST/'verification'
NODES=[('nx-upg-cp','10.250.11.11',22011),('nx-upg-w1','10.250.11.12',22012),('nx-upg-w2','10.250.11.13',22013)]
KEY=STATE/'lab_ed25519'
LOG=EVIDENCE/'commands.jsonl'

def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def clean(s):
    s=re.sub(r'\b[a-z0-9]{6}\.[a-z0-9]{16}\b','<REDACTED_BOOTSTRAP_TOKEN>',str(s))
    return s.replace(str(STATE),'<EPHEMERAL_LAB_STATE>')
def run(name,cmd,input=None,timeout=900,check=True,record=True):
    start=time.monotonic(); p=subprocess.run(cmd,input=input,text=True,capture_output=True,timeout=timeout)
    event={'time_utc':now(),'step':clean(name),'command':clean(shlex.join(cmd)),'exit_code':p.returncode,'seconds':round(time.monotonic()-start,3),'stdout':clean(p.stdout),'stderr':clean(p.stderr)}
    if record:
        EVIDENCE.mkdir(parents=True,exist_ok=True)
        with LOG.open('a') as f:f.write(json.dumps(event)+'\n')
        print(json.dumps({k:event[k] for k in ('time_utc','step','exit_code','seconds')}),flush=True)
    if check and p.returncode:raise RuntimeError(f'{name}: '+clean(p.stderr[-1500:]))
    return p
def ssh(node,command,input=None,**kwargs):
    name,ip,port=node
    cmd=['ssh','-i',str(KEY),'-p',str(port),'-o','ConnectTimeout=5','-o','StrictHostKeyChecking=accept-new','-o',f'UserKnownHostsFile={STATE}/known_hosts','ubuntu@127.0.0.1',command]
    return run(name+': '+command[:95],cmd,input=input,**kwargs)
def kubectl(command,**kwargs): return ssh(NODES[0],'sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl '+command,**kwargs)
def diagnostics(stage):
    commands={
      'admin_subject':"sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf config view --raw -o jsonpath='{.users[0].user.client-certificate-data}' | base64 -d | openssl x509 -noout -subject -issuer -dates",
      'admin_whoami':'sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl auth whoami -o json',
      'admin_deployment_authorization':'sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl auth can-i get deployments.apps -n upgrade-smoke',
      'admin_raw_deployment_get':'sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get --raw=/apis/apps/v1/namespaces/upgrade-smoke/deployments',
      'binding_readonly_breakglass':'sudo KUBECONFIG=/etc/kubernetes/super-admin.conf kubectl get clusterrolebinding kubeadm:cluster-admins -o json',
      'role_readonly_breakglass':'sudo KUBECONFIG=/etc/kubernetes/super-admin.conf kubectl get clusterrole cluster-admin -o json',
      'kubelet_binding_readonly_breakglass':'sudo KUBECONFIG=/etc/kubernetes/super-admin.conf kubectl get clusterrolebinding kubeadm:apiserver-kubelet-client -o json',
      'controller_readonly_breakglass':'sudo KUBECONFIG=/etc/kubernetes/super-admin.conf kubectl -n kube-system logs kube-controller-manager-nx-upg-cp --tail=35',
    }
    out={}
    for label,command in commands.items():
        try:
            p=ssh(NODES[0],command,check=False,timeout=25)
            out[label]={'exit_code':p.returncode,'stdout':clean(p.stdout),'stderr':clean(p.stderr)}
        except Exception as exc:out[label]={'error':clean(str(exc))}
    save('diagnostics-'+stage+'.json',{'captured_utc':now(),'scope':'Read-only authorization diagnostics. super-admin.conf is used only to inspect role/binding/controller state, never as the application acceptance identity.','checks':out})
def app_gate(stage):
    attempts=[];deadline=time.monotonic()+180;good_since=None;attempt=0;diagnosed=False
    while time.monotonic()<deadline:
        attempt+=1
        ready=kubectl('--request-timeout=8s get --raw=/readyz',timeout=15,check=False)
        can=kubectl('--request-timeout=8s auth can-i get deployments.apps -n upgrade-smoke',timeout=15,check=False)
        p=kubectl('--request-timeout=8s -n upgrade-smoke rollout status deployment/web --timeout=12s',timeout=20,check=False) if ready.returncode==0 and can.returncode==0 else can
        ok=ready.returncode==0 and can.returncode==0 and can.stdout.strip()=='yes' and p.returncode==0
        attempts.append({'attempt':attempt,'time_utc':now(),'readyz_exit':ready.returncode,'authorization_exit':can.returncode,'authorization':can.stdout.strip(),'exit_code':p.returncode,'stdout':p.stdout,'stderr':ready.stderr+can.stderr+p.stderr})
        if ok:
            if good_since is None:good_since=time.monotonic()
            if time.monotonic()-good_since>=10:
                who=kubectl('--request-timeout=8s auth whoami -o json',timeout=15)
                save('application-gate-'+stage+'.json',{'identity':'kubernetes-admin using admin.conf','identity_review':json.loads(who.stdout),'attempts':attempts,'stable_for_at_least_seconds':10,'passed':True});return
        else:
            good_since=None
            if not diagnosed and 'forbidden' in (ready.stderr+can.stderr+p.stderr).lower():diagnostics(stage+'-first-forbidden');diagnosed=True
        time.sleep(3)
    save('application-gate-'+stage+'.json',{'identity':'kubernetes-admin using admin.conf','attempts':attempts,'passed':False})
    raise RuntimeError('Normal-admin application gate failed after bounded retries: '+clean(p.stderr))
def node_gate(name,target):
    deadline=time.monotonic()+180;attempts=[]
    while time.monotonic()<deadline:
        p=kubectl('--request-timeout=8s get node '+name+' -o json',timeout=15,check=False)
        if p.returncode==0:
            node=json.loads(p.stdout);version=node['status']['nodeInfo']['kubeletVersion'];ready=next(x['status'] for x in node['status']['conditions'] if x['type']=='Ready')
            attempts.append({'time_utc':now(),'version':version,'ready':ready})
            if version=='v'+target and ready=='True':
                save('node-gate-'+target+'-'+name+'.json',{'passed':True,'attempts':attempts});return
        else:attempts.append({'time_utc':now(),'exit_code':p.returncode,'stderr':p.stderr})
        time.sleep(3)
    save('node-gate-'+target+'-'+name+'.json',{'passed':False,'attempts':attempts})
    raise RuntimeError('Node did not report both the target kubelet version and Ready: '+name)
def save(name,value):
    EVIDENCE.mkdir(parents=True,exist_ok=True);(EVIDENCE/name).write_text(json.dumps(value,indent=2))
def download():
    import urllib.request
    STATE.mkdir(parents=True,exist_ok=True);STATE.chmod(0o700)
    url='https://cloud-images.ubuntu.com/releases/resolute/release/ubuntu-26.04-server-cloudimg-amd64.img'
    expected='28e6cfe70a195c262710462f8047639f7948b48adcb4a3f1417fe1a53850ab6d'
    image=STATE/'base.img'
    if not image.exists():
        with urllib.request.urlopen(url,timeout=60) as response,image.open('wb') as out:
            while chunk:=response.read(1024*1024):out.write(chunk)
    actual=hashlib.sha256(image.read_bytes()).hexdigest()
    if actual!=expected:raise RuntimeError('The moving Ubuntu release URL no longer matches the tested image. Select and verify a release deliberately; do not silently accept the new image.')
    save('image-source.json',{'source':url,'sha256':actual,'verified_against':'https://cloud-images.ubuntu.com/releases/resolute/release/SHA256SUMS','flannel_source':'https://github.com/flannel-io/flannel/releases/download/v0.28.11/kube-flannel.yml','flannel_local_change':'Explicit --iface=ens4 for the second QEMU NIC; no guest NIC rename.'})
    print('OFFICIAL_IMAGE_HASH_VERIFIED',flush=True)
def prepare():
    if not (STATE/'base.img').is_file():raise RuntimeError('Download the official Ubuntu cloud image and verify SHA256SUMS first.')
    if any((STATE/(n[0]+'.pid')).exists() for n in NODES):raise RuntimeError('A lab PID file already exists; inspect it rather than overwrite.')
    STATE.mkdir(parents=True,exist_ok=True);STATE.chmod(0o700)
    if not KEY.exists():run('ephemeral key',['ssh-keygen','-q','-t','ed25519','-N','','-C','nextrazen-disposable-upgrade-lab','-f',str(KEY)],record=False)
    pub=KEY.with_suffix('.pub').read_text().strip()
    for i,node in enumerate(NODES):
        name,ip,port=node;natmac=f'52:54:00:11:{i+1:02x}:01';clumac=f'52:54:00:11:{i+1:02x}:02'
        (STATE/f'{name}-user.yaml').write_text('#cloud-config\nhostname: '+name+'\nmanage_etc_hosts: true\nssh_pwauth: false\nusers:\n  - name: ubuntu\n    groups: [sudo]\n    sudo: ALL=(ALL) NOPASSWD:ALL\n    shell: /bin/bash\n    ssh_authorized_keys:\n      - '+pub+'\n')
        (STATE/f'{name}-meta.yaml').write_text('instance-id: '+name+'-20261211\nlocal-hostname: '+name+'\n')
        (STATE/f'{name}-net.yaml').write_text(f'version: 2\nethernets:\n  nat:\n    match: {{macaddress: "{natmac}"}}\n    dhcp4: true\n    optional: true\n  cluster:\n    match: {{macaddress: "{clumac}"}}\n    addresses: [{ip}/24]\n    optional: true\n')
        run(name+' cloud seed',['cloud-localds','--network-config',str(STATE/f'{name}-net.yaml'),str(STATE/f'{name}-seed.iso'),str(STATE/f'{name}-user.yaml'),str(STATE/f'{name}-meta.yaml')])
        run(name+' overlay disk',['qemu-img','create','-f','qcow2','-F','qcow2','-b',str(STATE/'base.img'),str(STATE/f'{name}.qcow2'),'24G'])
        import grp
        cmd=['sudo','-n','setpriv','--reuid='+str(os.getuid()),'--regid='+str(os.getgid()),'--groups='+str(os.getgid())+','+str(grp.getgrnam('kvm').gr_gid),'qemu-system-x86_64','-name',name,'-enable-kvm','-cpu','host','-smp','2','-m','4096','-drive',f'file={STATE}/{name}.qcow2,if=virtio,format=qcow2','-drive',f'file={STATE}/{name}-seed.iso,if=virtio,format=raw,readonly=on','-netdev',f'user,id=nat,hostfwd=tcp:127.0.0.1:{port}-:22','-device',f'virtio-net-pci,netdev=nat,mac={natmac}','-netdev','socket,id=cluster,mcast=230.77.11.22:24711','-device',f'virtio-net-pci,netdev=cluster,mac={clumac}','-display','none','-serial',f'file:{STATE}/{name}-serial.log','-daemonize','-pidfile',str(STATE/f'{name}.pid')]
        run(name+' start VM',cmd)
    save('resource-ledger.json',{'created_utc':now(),'type':'local QEMU/KVM VMs','cloud_resources':[],'existing_cluster_modified':False,'vms':[{'name':n,'private_ip':ip,'localhost_ssh_port':port,'vcpus':2,'ram_mib':4096,'overlay_disk_gib':24} for n,ip,port in NODES]})
    for node in NODES:
        deadline=time.monotonic()+300
        while time.monotonic()<deadline:
            p=ssh(node,'cloud-init status --wait',check=False,timeout=45,record=False)
            if p.returncode==0:break
            time.sleep(3)
        else:raise RuntimeError(f'{node[0]} did not become ready; inspect serial log')
        ssh(node,'hostname; uname -r; cat /etc/os-release | head -n 4; ip -4 -brief address; ping -c 1 -W 2 10.250.11.11',timeout=30)
    print('PREPARED',flush=True)
def bootstrap():
    inventory={'all':{'children':{'lab':{'hosts':{n:{'ansible_host':'127.0.0.1','ansible_port':port,'ansible_user':'ubuntu','ansible_ssh_private_key_file':str(KEY),'ansible_ssh_common_args':f'-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={STATE}/known_hosts','node_ip':ip} for n,ip,port in NODES}}}}}
    (STATE/'inventory.json').write_text(json.dumps(inventory))
    (STATE/'ansible.cfg').write_text('[defaults]\nhost_key_checking = True\nretry_files_enabled = False\ntimeout = 15\n')
    run('Ansible bootstrap three disposable guests',['env','ANSIBLE_CONFIG='+str(STATE/'ansible.cfg'),'ansible-playbook','-i',str(STATE/'inventory.json'),str(HERE/'ansible/bootstrap.yml')],timeout=1200)
    ssh(NODES[0],'sudo kubeadm init --kubernetes-version v1.35.12 --apiserver-advertise-address=10.250.11.11 --pod-network-cidr=10.244.0.0/16 --node-name nx-upg-cp --skip-token-print',timeout=600)
    join=ssh(NODES[0],'sudo kubeadm token create --print-join-command',record=False).stdout.strip()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(lambda n:ssh(n,'sudo '+join+' --node-name '+n[0],timeout=600),NODES[1:]))
    ssh(NODES[0],"sudo kubeadm token list | awk 'NR>1 {print $1}' | xargs -r sudo kubeadm token delete",timeout=30)
    flannel=(HERE/'kube-flannel-v0.28.11.yaml').read_text()
    kubectl('apply -f -',input=flannel,timeout=60)
    kubectl('wait --for=condition=Ready nodes --all --timeout=240s',timeout=260)
    kubectl('apply -f -',input=(HERE/'smoke.yaml').read_text(),timeout=60)
    kubectl('-n upgrade-smoke rollout status deployment/web --timeout=180s',timeout=200)
    validate('baseline-1.35.12')
    diagnostics('baseline-1.35.12')
def validate(stage):
    a=kubectl('get nodes -o json',timeout=45); nodes=json.loads(a.stdout)
    b=kubectl('-n upgrade-smoke get deployment,pods,svc,pdb -o wide',timeout=45)
    kubectl('-n upgrade-smoke rollout status deployment/web --timeout=120s',timeout=140)
    kubectl('-n upgrade-smoke delete pod dns-probe --ignore-not-found --wait=true',timeout=45)
    kubectl('-n upgrade-smoke run dns-probe --image=busybox:1.37.0 --restart=Never --command -- sh -c '+shlex.quote('nslookup web.upgrade-smoke.svc.cluster.local && wget -qO- -T 5 http://web.upgrade-smoke.svc.cluster.local | head -n 3'),timeout=60)
    kubectl('-n upgrade-smoke wait --for=jsonpath="{.status.phase}"=Succeeded pod/dns-probe --timeout=120s',timeout=140)
    c=kubectl('-n upgrade-smoke logs dns-probe',timeout=30)
    save(stage+'.json',{'captured_utc':now(),'nodes':[{'name':n['metadata']['name'],'kubelet_version':n['status']['nodeInfo']['kubeletVersion'],'runtime':n['status']['nodeInfo']['containerRuntimeVersion'],'ready':next(x['status'] for x in n['status']['conditions'] if x['type']=='Ready')} for n in nodes['items']],'workload_output':b.stdout,'dns_http_output':c.stdout})
    print('VALIDATED '+stage,flush=True)
def pdb_gate():
    kubectl('-n upgrade-smoke patch pdb web --type=merge -p '+shlex.quote('{"spec":{"minAvailable":2}}'))
    p=kubectl('drain nx-upg-w1 --ignore-daemonsets --delete-emptydir-data --timeout=20s',timeout=35,check=False)
    if p.returncode==0:raise RuntimeError('Expected PDB to prevent the drain; it did not')
    kubectl('uncordon nx-upg-w1')
    kubectl('-n upgrade-smoke patch pdb web --type=merge -p '+shlex.quote('{"spec":{"minAvailable":1}}'))
    save('pdb-gate.json',{'captured_utc':now(),'blocked_drain_exit':p.returncode,'blocked_drain_output':p.stdout+p.stderr,'resolved_by':'Reviewed minAvailable 2→1 for the two-replica disposable workload; no force eviction.'})
def monitor_start():
    ip=kubectl('-n upgrade-smoke get svc web -o jsonpath="{.spec.clusterIP}"').stdout.strip()
    script='''#!/bin/bash
while true; do
  printf '%s\\t' "$(date -u +%FT%TZ)"
  curl -sS -o /dev/null --max-time 2 -w '%{http_code}\\t%{time_total}\\t' "$1" 2>/dev/null || true
  curl -sS -o /dev/null --max-time 2 --cacert /etc/kubernetes/pki/ca.crt -w '%{http_code}\\t%{time_total}\\n' https://10.250.11.11:6443/livez 2>/dev/null || true
  sleep 1
done
'''
    command="cat >/var/tmp/nextrazen-availability.sh; chmod 700 /var/tmp/nextrazen-availability.sh; nohup /var/tmp/nextrazen-availability.sh http://"+ip+" >/var/tmp/nextrazen-availability.tsv 2>/var/tmp/nextrazen-availability.err </dev/null & echo $! >/var/tmp/nextrazen-availability.pid; echo MONITOR_STARTED"
    ssh(NODES[0],'sudo bash -c '+shlex.quote(command),input=script)
def monitor_stop():
    p=ssh(NODES[0],"sudo bash -c 'kill $(cat /var/tmp/nextrazen-availability.pid); cat /var/tmp/nextrazen-availability.tsv'")
    (EVIDENCE/'availability.tsv').write_text(p.stdout)
    rows=[]
    for line in p.stdout.splitlines():
        parts=line.split('\t')
        if len(parts)==5:rows.append(parts)
    summary={'captured_utc':now(),'samples':len(rows),'application_http_200':sum(r[1]=='200' for r in rows),'application_non_200':sum(r[1]!='200' for r in rows),'api_livez_200':sum(r[3]=='200' for r in rows),'api_livez_non_200':sum(r[3]!='200' for r in rows),'sampling_interval':'One second sleep plus request duration; two second timeout per endpoint','scope':'One local three-VM rehearsal; not an SLA or performance guarantee.'}
    save('availability-summary.json',summary)
def upgrade(target):
    if not re.fullmatch(r'1\.[0-9]+\.[0-9]+',target):raise ValueError('Target must be a plain Kubernetes 1.x.y version')
    current=json.loads(kubectl('version -o json').stdout)['serverVersion']['gitVersion'].lstrip('v').split('.')
    if int(target.split('.')[1]) not in (int(current[1]),int(current[1])+1):raise ValueError('Refusing to skip a Kubernetes minor version')
    script=(HERE/'upgrade-packages.sh').read_text()
    ssh(NODES[0],'sudo bash -s -- '+target+' kubeadm',input=script)
    ssh(NODES[0],'sudo kubeadm upgrade plan v'+target,timeout=180)
    ssh(NODES[0],'sudo kubeadm upgrade apply v'+target+' -y',timeout=600)
    for node in NODES:
        name=node[0]
        kubectl('drain '+name+' --ignore-daemonsets --delete-emptydir-data --timeout=120s',timeout=150)
        if node!=NODES[0]:
            ssh(node,'sudo bash -s -- '+target+' kubeadm',input=script)
            ssh(node,'sudo kubeadm upgrade node',timeout=180)
        ssh(node,'sudo bash -s -- '+target+' kubelet',input=script)
        node_gate(name,target)
        kubectl('uncordon '+name)
        app_gate(target+'-'+name)
    validate('upgraded-'+target)
def cleanup():
    stopped=[]
    for name,_,_ in NODES:
        pidfile=STATE/(name+'.pid')
        if not pidfile.exists():continue
        pid=int(pidfile.read_text().strip()); proc=pathlib.Path('/proc')/str(pid)
        if proc.exists():
            cmd=(proc/'cmdline').read_bytes().decode(errors='replace')
            if name not in cmd or str(STATE) not in cmd:raise RuntimeError('Refusing to stop a process outside this lab')
            os.kill(pid,signal.SIGTERM)
            for _ in range(50):
                if not proc.exists():break
                time.sleep(.1)
            if proc.exists():os.kill(pid,signal.SIGKILL)
        stopped.append(name)
    # Exact, prevalidated lab directory only. Never remove the parent state root.
    assert STATE.resolve()==pathlib.Path.home()/'.local/state/nextrazen-k8s-upgrade-20261211'
    import shutil
    if STATE.exists():shutil.rmtree(STATE)
    save('cleanup.json',{'checked_utc':now(),'vms_stopped':stopped,'ephemeral_directory_removed':not STATE.exists(),'cloud_resources_created':0,'existing_cluster_modified':False,'software_prerequisite_note':'Official Ubuntu QEMU packages remain installed as reusable host tooling; no lab VMs, guest disks, SSH keys or seed images retained.'})
    print('CLEANUP_VERIFIED',flush=True)
def finish():
    """Finish an already bootstrapped rehearsal and always remove every VM."""
    success=False;error=None;started=now()
    try:
        upgrade('1.36.8')
        upgrade('1.37.4')
        kubectl('-n kube-system get pods -o wide')
        kubectl('-n upgrade-smoke get pods -o jsonpath='+shlex.quote('{range .items[*]}{.metadata.name}{"\\t"}{.status.containerStatuses[0].imageID}{"\\n"}{end}'))
        success=True
    except BaseException as exc:
        error=clean(str(exc))
        try:diagnostics('failure-before-cleanup')
        except Exception:pass
        raise
    finally:
        try:monitor_stop()
        except Exception as exc:save('monitor-error.json',{'error':clean(str(exc))})
        cleanup()
        save('run-result.json',{'started_utc':started,'completed_utc':now(),'success':success,'error':error,'version_path':['1.35.12','1.36.8','1.37.4'],'existing_cluster_modified':False})
        build_report()
def all_stages():
    try:
        download();prepare();bootstrap()
        ssh(NODES[0],'sudo bash -s',input=(HERE/'backup-etcd.sh').read_text(),timeout=120)
        pdb_gate();monitor_start()
    except BaseException:
        cleanup();build_report();raise
    finish()
def build_report():
    import html
    records=[json.loads(line) for line in LOG.read_text().splitlines() if line.strip()] if LOG.exists() else []
    blocks=[]
    for r in records:
        output=(r.get('stdout','')+'\n'+r.get('stderr','')).strip()
        output=re.sub(r'\x1b\[[0-9;]*[A-Za-z]','',output)
        # Preserve readable, actual output; collapse terminal progress frames.
        output='\n'.join(line for line in output.replace('\r','\n').splitlines() if not line.startswith('Scanning processes...') and not line.startswith('Scanning linux images...'))
        if not output:continue
        blocks.append('<section><h2>'+html.escape(r['step'])+'</h2><p class="meta">'+html.escape(r['time_utc'])+' · exit '+str(r['exit_code'])+' · '+str(r['seconds'])+' seconds</p><pre>'+html.escape(output)+'</pre></section>')
    summaries=[]
    for name in ['baseline-1.35.12.json','pdb-gate.json','upgraded-1.36.8.json','upgraded-1.37.4.json','availability-summary.json','cleanup.json']:
        p=EVIDENCE/name
        if p.exists():summaries.append('<section id="'+html.escape(name.removesuffix('.json'))+'"><h2>'+html.escape(name)+'</h2><pre>'+html.escape(p.read_text())+'</pre></section>')
    page='''<!doctype html><html lang="en"><meta charset="utf-8"><title>Kubernetes upgrade lab — actual evidence</title><style>body{background:#edf3f9;color:#14243a;font:17px/1.6 system-ui;margin:0}main{max-width:1180px;margin:40px auto;padding:24px}h1{font-size:38px;line-height:1.2}h2{font-size:23px;margin-top:0}section{background:white;border-left:7px solid #1976c9;border-radius:10px;padding:24px;margin:24px 0;box-shadow:0 2px 6px #001b3415}section:nth-of-type(3n){border-color:#008b83}.meta{color:#60738a;font-size:14px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#102337;color:#e5edf6;padding:20px;border-radius:7px;font:14px/1.6 ui-monospace,monospace}.notice{background:#fff0c8;padding:22px;border-radius:9px}</style><main><h1>Kubernetes upgrade rehearsal: actual command evidence</h1><p class="notice">These are recorded CLI results from three disposable local QEMU/KVM virtual machines. This page is an evidence viewer, not a Kubernetes or cloud-provider console. The separate existing three-node cluster was inventoried read-only and was not upgraded or changed.</p>'''+''.join(summaries)+''.join(blocks)+'</main></html>'
    (EVIDENCE/'evidence.html').write_text(page)
    print('EVIDENCE_REPORT_READY',flush=True)
if __name__=='__main__':
    def interrupted(signum,frame):raise RuntimeError('Lab run interrupted; cleaning owned resources')
    signal.signal(signal.SIGTERM,interrupted)
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['download','prepare','bootstrap','pdb-gate','monitor-start','monitor-stop','upgrade','validate','cleanup','finish','report','all']);p.add_argument('--target',default='1.36.8');a=p.parse_args()
    if a.stage=='upgrade':upgrade(a.target)
    elif a.stage=='validate':validate('manual-validation')
    elif a.stage=='pdb-gate':pdb_gate()
    elif a.stage=='monitor-start':monitor_start()
    elif a.stage=='monitor-stop':monitor_stop()
    elif a.stage=='report':build_report()
    elif a.stage=='all':all_stages()
    else:globals()[a.stage]()
