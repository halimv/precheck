"""Stage 5: Executor (run a protocol that passed stages 1-3 on the Hamilton STARlet).

The deck is built from the same deck config as stages 2-4 and the run uses the same compiled
statements, one IR step at a time, so progress can be reported per step and an abort takes
effect at the next step boundary. Tip and volume tracking stay on: PLR refuses a command its
world model says is unsafe before it reaches the instrument.

Backends:
- "star":       PyLabRobot's STARBackend over USB (the real instrument).
- "chatterbox": PLR's simulated backend, to rehearse the run and the setup flow without hardware.

Modes:
- "full":      every step.
- "tip_check": for each tip rack the protocol uses, pick up its first column and put it back.
               Moves no liquid; confirms the tip carrier sits where the deck config says.

Remote runs: macOS never enumerates the STAR, so its USB cable goes to a Raspberry Pi. There,
`python -m pipeline.stage5_executor serve` runs one execution for pipeline/remote.py over SSH: a JSON
request line on stdin, then events as JSON lines on stdout (everything else printed goes to stderr).
`{"abort": true}` on stdin, stdin closing (the SSH connection is gone) or SIGHUP/SIGTERM all stop
the run before its next step. A STARlet run holds an exclusive flock on the lock file the AHC bridge
uses (~/ahc/.star-bridge/lock), so the two never drive the instrument at the same time.
`python -m pipeline.stage5_executor status` reports what the page needs without touching the STAR.
"""

import argparse
import asyncio
import fcntl
import json
import os
import signal
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from pylabrobot.resources import set_tip_tracking, set_volume_tracking

from pipeline import deck as deck_module
from pipeline.deck import build_deck, machines
from pipeline.instrument import firmware_configuration
from pipeline.pipetting import (close_device, compiled_names, mounted_channels, open_device, return_tips,
                                set_manual_handler)
from pipeline.stage2_compiler import DEVICE_ACTIONS, translate_step, venus_troughs

BACKENDS = ("star", "chatterbox")
MODES = ("full", "tip_check")


class ExecutionError(RuntimeError):
    pass


def _step_coroutine(step: Dict[str, Any], kinds: Dict[str, str], troughs: frozenset = frozenset()):
    """Compile one IR step into `async def _step(lh, res)` with the stage-2 translation."""
    body = translate_step(step, kinds, troughs)
    src = "async def _step(lh, res):\n" + "\n".join("    " + line for line in body.splitlines())
    namespace: Dict[str, Any] = {**compiled_names(), "heater_shaker": deck_module.heater_shaker, "reach": deck_module.reach}
    exec(compile(src, f"<step {step.get('step')}>", "exec"), namespace)
    return namespace["_step"]


def tip_check_steps(protocol: Dict[str, Any], deck_config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The steps of a tip check: first used column of each tip rack, picked up and returned."""
    steps, seen = [], set()
    for s in protocol["steps"]:
        if s.get("action") == "tips_on" and s["labware"] not in seen:
            seen.add(s["labware"])
            steps.append({**s, "step": len(steps) + 1,
                          "description": f"Tip check: pick up {s['labware']} column {s['column']}"})
            steps.append({"step": len(steps) + 1, "action": "return_tips", "labware": s["labware"],
                          "channels": s.get("channels", [0]), "description": f"Tip check: return them to {s['labware']}"})
    return steps


def heater_shaker_by_hand(step: Dict[str, Any]) -> Dict[str, Any]:
    """A shake or incubate step as the manual step the operator does at the heater-shaker (the STAR backend cannot
    drive it yet): what to set and how long, the SOP's own wording kept. Everything else about the step is kept."""
    settings = []
    if step.get("temperature_c") is not None:
        settings.append(f"{step['temperature_c']:g} °C")
    if step.get("speed_rpm") is not None and (step["action"] == "shake" or step.get("temperature_c") is not None):
        settings.append(f"{step['speed_rpm']:g} rpm")
    seconds = float(step.get("duration_s") or 0)
    held = f"{seconds / 60:g} min" if seconds >= 120 and seconds % 60 == 0 else f"{seconds:g} s"
    what = ", ".join(settings) or "room temperature, no shaking"
    return {"step": step["step"], "action": "manual", "labware": step.get("labware"), "volume_ul": 0,
            "channels": step.get("channels", [0]), "sop": step.get("sop"),
            "instruction": f"On the heater-shaker holding {step.get('labware')}: {what} for {held}. "
                           f"({step.get('description', step['action'])}) Leave the plate where it is.",
            "duration_min": round(seconds / 60, 2), "description": step.get("description", "")}


class HardwareExecutor:
    """Runs a passing protocol. `on_event(kind, data)` receives "status", "step", "step_done",
    "done", "aborted" and "error"."""

    def __init__(self, deck_config: Dict[str, Any], backend: str = "star",
                 on_event: Optional[Callable[[str, Dict[str, Any]], None]] = None):
        if backend not in BACKENDS:
            raise ValueError(f"backend must be one of {BACKENDS}")
        self.deck_config = deck_config
        self.backend = backend
        self.emit = on_event or (lambda kind, data: print(f"[stage 5] {kind}: {data}"))
        self._abort = threading.Event()
        self._manual_done = threading.Event()  # set by confirm_manual(): the operator did the step the robot waits on
        self._manual_waiting = False

    def abort(self) -> None:
        """Stop before the next step starts. The step in progress finishes; tips stay mounted."""
        self._abort.set()

    def confirm_manual(self) -> bool:
        """The operator did the manual step the robot is waiting on. False when it is waiting on nothing."""
        if not self._manual_waiting:
            return False
        self._manual_done.set()
        return True

    async def _ask_operator(self, instruction: str) -> None:
        """The manual-step handler of a run on the robot: tell the page, then wait for confirm_manual (or an abort,
        which the next step boundary acts on). A rehearsal does not wait: nobody is at a simulated deck."""
        self._manual_done.clear()
        waiting = self.backend == "star"
        self.emit("manual", {"instruction": instruction, "waiting": waiting})
        if not waiting:
            return
        self._manual_waiting = True
        try:
            while not self._manual_done.is_set() and not self._abort.is_set():
                await asyncio.sleep(0.2)
        finally:
            self._manual_waiting = False
        self.emit("manual_done", {"instruction": instruction, "confirmed": self._manual_done.is_set()})

    def check_supported(self, protocol: Dict[str, Any]) -> None:
        """Nothing is refused now: manual steps wait for the operator, and on the STAR backend the heater-shaker's
        steps become manual ones (see heater_shaker_by_hand). Kept so the page and the Pi call one interface."""

    def run(self, protocol: Dict[str, Any], mode: str = "full") -> Dict[str, Any]:
        return asyncio.run(self._run(protocol, mode))

    async def _run(self, protocol: Dict[str, Any], mode: str) -> Dict[str, Any]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.check_supported(protocol)
        steps = protocol["steps"] if mode == "full" else tip_check_steps(protocol, self.deck_config)
        by_hand = [s for s in steps if self.backend == "star" and s.get("action") in DEVICE_ACTIONS]
        if by_hand:  # the STAR backend cannot drive the heater-shaker yet: its steps become manual ones
            steps = [heater_shaker_by_hand(s) if s in by_hand else s for s in steps]
            self.emit("by_hand", {"steps": [{"step": s["step"], "instruction": heater_shaker_by_hand(s)["instruction"]}
                                            for s in by_hand]})
        kinds = {lid: spec["kind"] for lid, spec in self.deck_config["labware"].items()}
        compiled = [None if s["action"] == "return_tips" else _step_coroutine(s, kinds, venus_troughs(self.deck_config)) for s in steps]

        set_tip_tracking(True)
        set_volume_tracking(True)
        set_manual_handler(self._ask_operator)
        deck, res = build_deck(self.deck_config, protocol.get("initial_volumes_ul"))
        lh = None
        started = time.time()
        done = 0
        self.emit("status", {"message": "Connecting to the STARlet and initializing (this can take a minute)..."
                             if self.backend == "star" else "Starting the ChatterBox rehearsal...",
                             "total": len(steps), "mode": mode, "backend": self.backend})
        try:
            lh = await open_device(deck, self.backend, firmware_configuration(self.deck_config))
            for machine in machines(res):
                await machine.setup()
            self.emit("status", {"message": "Instrument ready.", "total": len(steps)})
            for step, fn in zip(steps, compiled):
                if self._abort.is_set():
                    mounted = mounted_channels(lh)
                    self.emit("aborted", {"after_step": done, "total": len(steps), "tips_mounted": mounted})
                    return {"status": "ABORTED", "steps_done": done}
                self.emit("step", {"step": step["step"], "total": len(steps), "action": step["action"],
                                   "description": step.get("description", "")})
                t0 = time.time()
                if fn is None:  # return_tips (tip check only)
                    await return_tips(lh, use_channels=step.get("channels"))
                else:
                    await fn(lh, res)
                done += 1
                self.emit("step_done", {"step": step["step"], "total": len(steps), "seconds": round(time.time() - t0, 1)})
            self.emit("done", {"steps": done, "seconds": round(time.time() - started, 1), "mode": mode})
            return {"status": "DONE", "steps_done": done}
        except Exception as e:
            failed = steps[done] if done < len(steps) else None
            self.emit("error", {"step": failed and failed["step"], "description": failed and failed.get("description"),
                                "message": f"{type(e).__name__}: {e}"})
            return {"status": "ERROR", "steps_done": done, "error": str(e)}
        finally:
            set_manual_handler(None)
            for machine in machines(res):
                await machine.stop()
            if lh is not None:
                await close_device(lh)


# --- Remote runs: the machine the STARlet's USB cable is plugged into (see the module docstring) ---

STAR_USB_ID = (0x08AF, 0x8000)  # Hamilton Bonaduz AG ML STAR


def _lock_path(path: str) -> str:
    path = os.path.expanduser(path)
    return path if os.path.isabs(path) else os.path.join(os.path.expanduser("~"), path)


def lock_holder(path: str) -> Optional[str]:
    """The pid written in the lock file while another process holds it, else None. Takes nothing."""
    try:
        fd = os.open(_lock_path(path), os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return os.read(fd, 32).decode("ascii", "replace").strip() or "unknown"
    finally:
        os.close(fd)
    return None


def take_lock(path: str) -> int:
    """Exclusive, non-blocking flock with this pid written in it (the AHC bridge's convention). The lock
    goes with the process however it ends."""
    path = _lock_path(path)
    if not os.path.isdir(os.path.dirname(path)):
        raise ExecutionError(f"The STARlet lock's folder {os.path.dirname(path)} does not exist; "
                             "set star_lock in config/remote.json.")
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = os.read(fd, 32).decode("ascii", "replace").strip() or "unknown"
        os.close(fd)
        raise ExecutionError(f"Another program is driving the STARlet (pid {holder} holds {path}; the AHC bridge "
                             "uses this lock). Stop it first.") from None
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode("ascii"))
    return fd


def _lines(fd: int) -> Iterator[str]:
    """Lines read straight from a descriptor: a thread blocked in a buffered reader would hold its lock at exit."""
    buf = b""
    while True:
        chunk = os.read(fd, 4096)
        if not chunk:
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            yield line.decode("utf-8")


def serve(lock: str) -> int:
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)  # PLR's ChatterBox prints its commands: keep them out of the event stream
    sys.stdout = sys.stderr

    def emit(kind: str, data: Dict[str, Any]) -> None:
        try:
            out.write(json.dumps({"kind": kind, "data": data}) + "\n")
        except OSError:
            pass  # the Mac side is gone; stdin closing aborts the run

    lines = _lines(0)
    request = json.loads(next(lines, "null") or "null")
    if not request:
        emit("result", {"status": "ERROR", "error": "no request"})
        return 2
    executor = HardwareExecutor(request["deck_config"], backend=request["backend"], on_event=emit)

    def watch() -> None:
        for line in lines:
            message = json.loads(line) if line.strip() else {}
            if message.get("abort"):
                executor.abort()
            elif message.get("confirm_manual"):
                executor.confirm_manual()
        executor.abort()  # stdin closed: nobody is watching this run any more

    threading.Thread(target=watch, daemon=True).start()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, lambda *_: executor.abort())

    fd = None
    try:
        if request["backend"] == "star":
            fd = take_lock(lock)
        result = executor.run(request["protocol"], mode=request.get("mode", "full"))
    except Exception as e:
        emit("error", {"message": f"{type(e).__name__}: {e}"})
        result = {"status": "ERROR", "error": str(e)}
    finally:
        if fd is not None:
            os.close(fd)
    emit("result", result)
    return 0 if result["status"] == "DONE" else 1


def status(lock: str) -> Dict[str, Any]:
    """What the Execute page shows about this machine. Lists USB devices; opens none."""
    import importlib.metadata
    from pipeline.remote import code_digest

    info: Dict[str, Any] = {"pylabrobot": importlib.metadata.version("pylabrobot"),
                            "python": sys.version.split()[0], "digest": code_digest()}
    try:
        import libusb_package
        info["star_connected"] = bool(list(libusb_package.find(idVendor=STAR_USB_ID[0], idProduct=STAR_USB_ID[1],
                                                                 find_all=True)))
    except Exception as e:  # no USB support installed, or no libusb
        info["star_connected"], info["usb_error"] = None, f"{type(e).__name__}: {e}"
    info["lock"] = {"path": _lock_path(lock), "held_by": lock_holder(lock)}
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Stage 5 on the machine the STARlet is plugged into.")
    parser.add_argument("command", choices=["serve", "status"])
    parser.add_argument("--lock", default="ahc/.star-bridge/lock",
                        help="lock file shared with the AHC bridge (relative to the home folder)")
    args = parser.parse_args()
    if args.command == "status":
        print(json.dumps(status(args.lock)))
    else:
        sys.exit(serve(args.lock))
