"""Read-only checks for explicitly configured local VirtualBox guests."""
import os,re,shutil,subprocess
from pathlib import Path


def virtualbox_state(spec):
    vm=spec.get('virtualbox_vm')
    if not vm:return None
    executable=spec.get('vboxmanage') or shutil.which('VBoxManage.exe' if os.name=='nt' else 'VBoxManage')
    if not executable and os.name=='nt':
        candidate=Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Oracle/VirtualBox/VBoxManage.exe'
        if candidate.is_file():executable=str(candidate)
    if not executable:return None
    try:
        result=subprocess.run([executable,'showvminfo',vm,'--machinereadable'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=5,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    except (OSError,subprocess.TimeoutExpired):return None
    state=re.search(r'^VMState="([^"\r\n]+)"',result.stdout,re.M)
    return state[1] if result.returncode==0 and state else None
