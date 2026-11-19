"""Run the whole comparison: AHC alone, AHC + PreCheck and PreCheck alone, on each SOP, a few trials each, a few at a
time; then write RESULTS.md.

    python run_eval.py --ahc ../../ahc --agent-python ../../ARGUS/.venv/bin/python [--trials 3] [--jobs 4]

`--ahc` is the AHC checkout both AHC arms use (its .venv has ahc-mcp; its skills/lab-hardware is the agent's
instructions). `--agent-python` is a Python with `claude_agent_sdk`, `mcp` and `ahc` for the AHC-alone arm. Every
trial runs in its own folder under results_3arm/, so nothing is shared between them. A trial already recorded is
not run again (delete its file in results_3arm/trials/ to rerun it).
"""

import argparse
import concurrent.futures
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOPS = ("serial_dilution", "dna_extraction")
ARMS = ("agent_ahc", "precheck_ahc", "precheck")


def command(arm: str, sop: str, k: int, a) -> list:
    out = str(a.out)
    ahc_python = str(a.ahc / ".venv" / "bin" / "python")
    if arm == "agent_ahc":
        return [str(a.agent_python), str(HERE / "run_agent_ahc.py"), sop, str(k), "--out", out,
                "--ahc-mcp", str(a.ahc / ".venv" / "bin" / "ahc-mcp"), "--skill", str(a.ahc / "skills" / "lab-hardware")]
    return [sys.executable, str(HERE / "run_precheck.py"), sop, str(k), "--arm", arm, "--out", out,
            "--ahc-python", ahc_python]


def trial_file(arm: str, sop: str, k: int, out: Path) -> Path:
    return out / "trials" / f"{arm}_{sop}_t{k}.json"


def run(job, a) -> str:
    arm, sop, k = job
    if trial_file(arm, sop, k, a.out).exists():
        return f"{arm} {sop} t{k}: already recorded"
    started = time.time()
    log = a.out / "logs" / f"{arm}_{sop}_t{k}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as f:
        proc = subprocess.run(command(arm, sop, k, a), cwd=HERE, stdout=f, stderr=subprocess.STDOUT)
    last = log.read_text().strip().splitlines()[-1:] or [""]
    return f"{arm} {sop} t{k}: exit {proc.returncode} in {time.time() - started:.0f} s | {last[0][:200]}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ahc", type=Path, required=True)
    ap.add_argument("--agent-python", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=HERE / "results_3arm")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--arms", nargs="*", default=list(ARMS), choices=ARMS)
    ap.add_argument("--sops", nargs="*", default=list(SOPS), choices=SOPS)
    a = ap.parse_args()
    a.ahc, a.out = a.ahc.resolve(), a.out.resolve()
    jobs = [(arm, sop, k) for k in range(1, a.trials + 1) for sop in a.sops for arm in a.arms]
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
        for line in pool.map(lambda j: run(j, a), jobs):
            print(line, flush=True)
    subprocess.run(["uv", "run", "--quiet", "python", str(HERE / "report.py"), str(a.out)], cwd=HERE.parent / "plugin")


if __name__ == "__main__":
    main()
