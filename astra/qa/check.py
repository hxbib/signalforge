"""Run offline regressions, check work dependencies and verify included files against the handoff manifest."""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]

def check():
    tasks=json.loads((ROOT/"ops/tasks.json").read_text())
    by_id={t["id"]:t for t in tasks}
    assert len(by_id)==len(tasks)
    done=set()
    while len(done)<len(tasks):
        ready={t["id"] for t in tasks if t["id"] not in done and set(t["after"])<=done}
        if not ready:
            raise ValueError("task graph cycle or unknown dependency")
        done.update(ready)
    with (ROOT/"ops/gates.csv").open() as f:
        gates=list(csv.DictReader(f))
    assert gates and len({g["id"] for g in gates})==len(gates)
    manifest=ROOT/"MANIFEST.json"
    if "--verify-handoff" in sys.argv:
        for name,digest in json.loads(manifest.read_text())["files"].items():
            if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
                raise ValueError("changed handoff file: "+name)
    subprocess.run([sys.executable,"-m","unittest","discover","-s","reference","-p","test*.py","-v"],cwd=ROOT,check=True)
    print(f"{len(tasks)} work items, {len(gates)} release gates",flush=True)
if __name__=="__main__":
    check()

