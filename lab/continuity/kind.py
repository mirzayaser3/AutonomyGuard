"""Check the chart against a disposable GitHub runner's local Kind fixture."""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import guard


def main():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run only in the disposable continuity workflow")
    context = "kind-ag-continuity"
    current = subprocess.check_output(["kubectl", "config", "current-context"], text=True).strip()
    if current != context:
        raise RuntimeError("Unexpected cluster")
    kubectl = ["kubectl", "--context", context, "-n", "ag-lab-continuity"]
    name = "deployment/guard-ag-origin"

    def scale(n):
        subprocess.run(kubectl + ["scale", name, "--replicas=" + str(n)], check=True, timeout=20)

    pid = "sample-origin"
    rid = guard.api(18080, "runs", {"profile": pid})["id"]
    isolated = False
    try:
        deadline = time.monotonic() + 210
        while time.monotonic() < deadline:
            run = guard.api(18080, "runs/" + rid)["report"]
            if run["phase"] == "await_isolation" and not isolated:
                isolated = True
                scale(0)
            if run["phase"] == "await_recovery" and isolated:
                scale(1)
                isolated = False
            if run["status"] != "running":
                break
            time.sleep(0.5)
    finally:
        if isolated:
            scale(1)
    doc = guard.api(18080, "runs/" + rid + "/evidence")
    run = doc["report"]
    print(run["phase"], run["message"], run["results"])
    assert doc["verified"] and run["phase"] == "complete"
    assert [c["outcome"] for c in run["results"]] == ["pass", "fail", "pass"]
    review = guard.api(18080, "continuity")
    assert guard.continuity_gate(review, pid, None, 3600)[0] == 1
    assert guard.continuity_gate(review, pid, 72, 3600)[0] == 2
    assert b"Sample origin outage" in guard.api(18080, "continuity/report")


if __name__ == "__main__":
    main()
