"""One trial of a PreCheck arm: PreCheck turns an SOP into a checked, repaired protocol.

The same SOP text the agent gets goes to PreCheck's CLI, unchanged, in a fresh working folder per trial:

    pipeline.py <sop.txt> --target <target> --yes --no-visualize

Two arms:
- "PreCheck alone" (`--arm precheck`, target plr): PyLabRobot's labware and devices, not limited by AHC. Its healed IR
  is scored with `score.py` (the liquid moves the IR makes, as AHC would record them).
- "AHC + PreCheck" (`--arm precheck_ahc`, target ahc): AHC mode, so the protocol is written only when AHC's own loader
  would load its deck; then it runs in AHC's simulator, step by step, through AHC's tools with no model
  (plugin/pipeline/ahc_replay.py), and AHC's run log is scored exactly as the agent's is.

What the models were paid is the pipeline's own count: reading the requirements, drafting, and every repair round.

    python run_precheck.py dna_extraction 1 --arm precheck_ahc --out results --ahc-python <AHC's python>
"""

import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import score

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent / "plugin"
SOPS = {"dna_extraction": HERE / "sops" / "dna_extraction.txt", "serial_dilution": HERE / "sops" / "serial_dilution.txt"}
ARMS = {"precheck": ("plr", "PreCheck alone"), "precheck_ahc": ("ahc", "AHC + PreCheck"), "precheck_lab": ("lab", "PreCheck (lab)")}


def _costs(log: str) -> Dict[str, float]:
    """The pipeline's last "Model cost so far" line: what it paid for drafting and repairs, USD."""
    found = re.findall(r"Model cost so far: \$([0-9.]+) \(requirements and drafting \$([0-9.]+), repairs \$([0-9.]+)\)", log)
    if not found:
        drafted = re.findall(r"attempt\(s\), \$([0-9.]+)", log)
        return {"total": float(drafted[-1]) if drafted else 0.0, "drafting": float(drafted[-1]) if drafted else 0.0,
                "repairs": 0.0}
    total, drafting, repairs = (float(x) for x in found[-1])
    return {"total": total, "drafting": drafting, "repairs": repairs}


def _replay(ir_path: Path, folder: Path, ahc_python: str) -> Dict[str, Any]:
    task = folder / "ahc_task"
    started = time.time()
    proc = subprocess.run([ahc_python, str(PLUGIN / "pipeline" / "ahc_replay.py"), str(ir_path), "--task", str(task),
                           "--ahc-mcp", str(Path(ahc_python).parent / "ahc-mcp")], capture_output=True, text=True)
    (folder / "ahc_replay.log").write_text(proc.stdout + "\n" + proc.stderr)
    record = json.loads((task / "replay.json").read_text()) if (task / "replay.json").exists() else {}
    rows: List[Dict[str, Any]] = []
    for log in sorted((task / ".ahc" / "runs").glob("*.jsonl")):
        rows += [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    return {"record": record, "rows": rows, "wall_s": round(time.time() - started, 1), "exit_code": proc.returncode,
            "tail": (proc.stdout + proc.stderr)[-1500:]}


def trial(sop: str, k: int, out: Path, arm: str, ahc_python: Optional[str] = None) -> Dict[str, Any]:
    target, label = ARMS[arm]
    folder = (out / arm / sop / f"t{k}").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PRECHECK_WORKDIR": str(folder)}
    if ahc_python:
        env["AHC_PYTHON"] = ahc_python  # the AHC whose loader AHC mode asks
    started = time.time()
    proc = subprocess.run(["uv", "run", "--quiet", "python", "pipeline.py", str(SOPS[sop]), "--target", target, "--yes",
                           "--no-visualize"], cwd=PLUGIN, env=env, capture_output=True, text=True)
    precheck_s = round(time.time() - started, 1)
    log = proc.stdout + "\n" + proc.stderr
    (folder / "precheck.log").write_text(log)
    healed = sorted((p for p in (folder / "healed").glob("*.json") if not p.stem.endswith(("_report", "_heal_log"))),
                    key=lambda p: p.stat().st_mtime)
    cost = _costs(log)
    record: Dict[str, Any] = {
        "arm": label, "target": target, "sop": sop, "trial": k, "folder": str(folder), "precheck_s": precheck_s,
        "wall_s": precheck_s, "exit_code": proc.returncode, "passed": bool(healed),
        "cost_usd": cost["total"], "cost": cost,
        # the models paid: the drafter's (the CLI says which) and each repair model that ran a round
        "models": sorted(set(m for line in re.findall(r"\[claude\] model\(s\): ([^;]+);", log) for m in line.split(", "))
                         | {m for m, n in re.findall(r"^\s+(claude-[a-z0-9-]+)\s+(\d+) round\(s\)", log, re.M) if int(n)}),
        "draft_attempts": int(m.group(1)) if (m := re.search(r"(\d+) attempt\(s\)", log)) else None,
        "draft_retries": {"not_usable": len(re.findall(r"\[draft\] attempt", log)),
                          "changed_the_sop": len(re.findall(r"\[fidelity\] attempt", log)),
                          "no_labware": len(re.findall(r"\[deck\] attempt", log))},
        "not_ahc_ready": "AHC would not load this deck" in log,
        "result_line": next((l.strip() for l in log.splitlines() if l.startswith(("PASSED", "NOT READY", "not written"))), None),
    }
    if not healed:
        record["score"] = {**score.score(sop, [], {}), "note": "no protocol passed, so nothing was written"}
        record["tail"] = log[-2500:]
        return record
    ir_path = healed[-1]
    protocol = json.loads(ir_path.read_text())
    report = json.loads(ir_path.with_name(f"{ir_path.stem}_report.json").read_text())
    deck = json.loads((folder / protocol["deck_config"]).read_text())
    kinds = {lid: spec["kind"] for lid, spec in deck["labware"].items()}
    used = {s.get("labware") for s in protocol["steps"]}
    record.update({
        "ir": str(ir_path), "steps": len(protocol["steps"]),
        "manual_steps": sum(1 for s in protocol["steps"] if s.get("action") == "manual"),
        "device_steps": len(report.get("device_steps") or []),
        "devices": sorted({d["device"] for d in report.get("device_steps") or []}),
        "repair_rounds": report.get("repair_rounds"), "status": report.get("status"),
        "report_cost_usd": report.get("cost_usd"),
        "requirements_held": len((report.get("fidelity") or {}).get("requirements", [])),
        "ahc_not_on_layout": len((report.get("ahc") or {}).get("not_on_layout", [])),
        "ahc_loader": (report.get("ahc") or {}).get("loader"),
        "labware": sorted({spec.get("venus_type") or spec.get("factory") or "" for lid, spec in deck["labware"].items()
                           if lid in used} - {""}),
    })
    if arm != "precheck_ahc":
        record["score"] = score.score(sop, score.ir_ops(protocol, kinds), protocol.get("reagents", {}))
        return record
    # AHC + PreCheck: the protocol runs in AHC's simulator, and AHC's run log is what is scored
    run = _replay(ir_path, folder, ahc_python)
    rec = run["record"]
    labels = {**score.ahc_labels(run["rows"]), **{k: v for k, v in (protocol.get("reagents") or {}).items()}}
    record.update({
        "wall_s": round(precheck_s + run["wall_s"], 1), "ahc_s": run["wall_s"],
        "finished": bool(rec.get("finished")), "ahc_calls": len(rec.get("calls", [])),
        "refused_calls": 1 if rec.get("refused") else 0, "refused": rec.get("refused"),
        "ahc_manual_steps": rec.get("manual_steps", 0), "volumes_match": (rec.get("volumes_match") or {}).get("verdict"),
        "ahc_run_logs": rec.get("run_logs", []),
        "score": score.score(sop, score.ahc_ops(run["rows"]), labels),
        "ir_score": score.score(sop, score.ir_ops(protocol, kinds), protocol.get("reagents", {})),
    })
    if not rec:
        record["replay_tail"] = run["tail"]
    return record


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("sop", choices=sorted(SOPS))
    ap.add_argument("trial", type=int)
    ap.add_argument("--arm", choices=sorted(ARMS), default="precheck")
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--ahc-python", default=None, help="The Python AHC runs in (AHC mode's loader, and the replay)")
    a = ap.parse_args()
    if a.arm == "precheck_ahc" and not a.ahc_python:
        ap.error("--arm precheck_ahc needs --ahc-python")
    out = Path(a.out)
    record = trial(a.sop, a.trial, out, a.arm, a.ahc_python)
    path = out / "trials" / f"{a.arm}_{a.sop}_t{a.trial}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, default=str))
    s = record["score"]
    print(f"{record['arm']} {a.sop} t{a.trial}: passed={record['passed']} {s['correct']}/{s['of']} correct, "
          f"{record['wall_s']} s, ${record['cost_usd']:.3f}"
          + (f", AHC finished={record.get('finished')}" if a.arm == "precheck_ahc" else ""))


if __name__ == "__main__":
    main()
