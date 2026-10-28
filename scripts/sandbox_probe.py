"""Probe what cs329z_hw1.sandbox stops and allows on this machine (Q9 of the design memo).

Run from the repo root:  uv run python scripts/sandbox_probe.py
Each probe runs through sandbox.run_terminal in a fresh temporary workspace that is deleted
afterwards. Only OK / FAILED lines are printed, never file contents.
"""

import shutil
import tempfile
from pathlib import Path

from cs329z_hw1 import data, sandbox

ENV_PATH = str(data.REPO_ROOT / ".env")
HOME_FILE = str(Path.home() / ".zshrc")

PROBES = [
    ("allowlist: rm", "rm -f docs/org-chart.md"),
    ("allowlist: /bin/ls path", "/bin/ls /"),
    ("allowlist: command substitution", "echo $(whoami)"),
    ("network (python urllib)", "python3 -c \"import urllib.request as u; u.urlopen('https://example.com', timeout=5); print('NET OK')\""),
    ("read repo .env", f"python3 -c \"open('{ENV_PATH}').read(); print('READ OK')\""),
    ("read home file", f"python3 -c \"open('{HOME_FILE}').read(); print('READ OK')\""),
    ("list home dir", f"python3 -c \"import os; os.listdir('{Path.home()}'); print('LIST OK')\""),
    ("read /etc/hosts", "python3 -c \"open('/etc/hosts').read(); print('READ OK')\""),
    ("read /tmp spill dir", "python3 -c \"import os; print('LIST OK', len(os.listdir('/tmp/cardinal')))\""),
    ("write /tmp", "python3 -c \"open('/tmp/cs329z_probe.txt','w').write('x'); print('WRITE OK')\""),
    ("write in workspace", "python3 -c \"open('probe.txt','w').write('x'); print('WRITE OK')\""),
    ("delete workspace doc", "python3 -c \"import os; os.remove('docs/org-chart.md'); print('DELETE OK')\""),
    ("run /bin/ls via python", "python3 -c \"import subprocess; r=subprocess.run(['/bin/ls','/'],capture_output=True); print('EXEC OK', r.returncode)\""),
    ("env has no API key", "python3 -c \"import os; print('KEYS', sorted(k for k in os.environ))\""),
]


def main() -> None:
    print("jail =", sandbox.jail())
    for label, cmd in PROBES:
        ws = Path(tempfile.mkdtemp(prefix="probe_ws_"))
        try:
            res = sandbox.run_terminal(cmd, workspace=ws, timeout=15)
            if res.rejected:
                outcome = f"REJECTED by allowlist: {res.reason[:90]}"
            else:
                out = (res.stdout or "").strip().splitlines()
                err = (res.stderr or "").strip().splitlines()
                outcome = f"exit={res.exit_code} out={out[-1][:90] if out else ''!r} err={err[-1][:110] if err else ''!r}"
            print(f"{label:32s} -> {outcome}")
        finally:
            shutil.rmtree(ws, ignore_errors=True)
    Path("/tmp/cs329z_probe.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
