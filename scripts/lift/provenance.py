r"""Which build a watched record is of, and the refusal to compare a record of any other.

The rung comparisons (scripts/lift/compare_rungs.py, milestones.d3d_check) compare records of the original game watched
from outside with records of a lifted run. The watchers choose their program by its file name only, and the Steam
copy of the game (C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II) is another build under the same
name, so each watcher also writes, beside its records, what it saw of the program: a provenance file.

    <role>_provenance.json           scripts/lift/watch_game.py's monitor: the Direct3D record and the file opens
    <role>_rungs_provenance.json     scripts/lift/watch_rungs.py watch: the windows and the OutputDebugString log
    <role>_profile_provenance.json   scripts/lift/watch_rungs.py vfs-log: the copies of mods.log.txt and gfx.log.txt

each also kept as <role>_<date>_<time>_<sidecar>.json. A provenance names each process the watcher saw alive: its
image (path, SHA-256, the PE TimeDateStamp), the DLL beside it that holds the game (empire.retail.dll beside
Rome2.exe, lifted.dll beside live.exe), its bitness and start, and the compatibility layer Windows gives that path
(HKCU/HKLM ...\AppCompatFlags\Layers; it changes the client size and the environment, gate.compat_layer). vfs-log
cannot see which program wrote the file it copies: it names the image it is told (--image) and the folder.

THE PINNED BUILD. The original is the 2023 build the port is made from, in X:\decompilation\Total War Rome II:
Rome2.exe SHA-256 332de1aa..., TimeDateStamp 0x6480e753, and empire.retail.dll SHA-256 d0d9805f... (the hash
scripts/gen_startup_audit.py pins), TimeDateStamp 0x6480e696. original_refusal() gives "not compared: ..." for a
record without a provenance, one whose provenance names no process (the watcher did not see it alive), and one of
any image or DLL but these, and names a path under the Steam folder as such. lifted_refusal() gives it for a lifted
record whose live.exe or lifted.dll is not the checkout's generated/lifted/live one: a record of another build or an
older run. layer_note() says, without refusing, when the two sides ran under different layers.

THE LAUNCH. scripts/lift/run_original.py adds to each provenance its watchers wrote for a run a "launch" block: the
run's stamp, its mode (menu, battle or replay), the game's arguments, the user.script.txt switches and the replay's
SHA-256. The rungs compare start-up to the main menu, so original_refusal() refuses a record whose provenance names a
launch of any mode but menu (a battle or replay launch starts with other switches and never shows the menu). A
provenance with no launch block (the watchers run by hand, or the run_original.py run 20261130_210657, a launch to the
menu made before the block existed) says nothing of the launch and is compared as before.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import struct
import time
from functools import lru_cache
from pathlib import Path

PINNED_EXE_SHA256 = "332de1aac9303ce71dbee82fe2f8fcb9d2f82766ebd2e6943db6fe9dac30519d"
PINNED_DLL_SHA256 = "d0d9805f41b69f2e5e9a54fbe07c327f18e311e76116e219512ad328bde43528"
PINNED_EXE_TIMESTAMP = 0x6480E753
PINNED_DLL_TIMESTAMP = 0x6480E696
STEAM = "c:\\program files (x86)\\steam\\"  # lower case, compared with a lower-cased path
COMPANION = {"rome2.exe": "empire.retail.dll", "live.exe": "lifted.dll"}  # the DLL that holds the game, beside its runner
SIDECARS = {"d3d": "provenance", "files": "provenance", "windows": "rungs_provenance", "log": "rungs_provenance",
            "mods.log": "profile_provenance", "gfx.log": "profile_provenance"}
RECORD = {"d3d": "{role}.txt", "files": "{role}_files.txt", "windows": "{role}_windows.txt", "log": "{role}_log.txt",
          "mods.log": "{role}_mods.log.txt", "gfx.log": "{role}_gfx.log.txt"}  # the record of each kind a provenance vouches for
LAYERS = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
LAUNCH = "launch"  # the block run_original.py adds to a provenance of its run: stamp, mode, arguments, switches, replay
REFERENCE_MODE = "menu"  # the launch the rungs compare: start-up to the main menu


@lru_cache(maxsize=16)
def _sha256(path: str, size: int, mtime: int) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256(path: Path) -> str:
    """The file's SHA-256, remembered while its size and modification time stay (lifted.dll is over 1 GB)."""
    st = Path(path).stat()
    return _sha256(str(path), st.st_size, st.st_mtime_ns)


def pe_timestamp(path: Path) -> int | None:
    """The TimeDateStamp of a PE file's header; None for a file that is not one."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        return struct.unpack_from("<I", head, pe + 8)[0] if head[pe:pe + 4] == b"PE\0\0" else None
    except (OSError, struct.error):
        return None


def layer(exe: Path) -> str:
    """The compatibility layer value Windows keeps for this path, HKCU then HKLM; empty when there is none. Read only."""
    try:
        import winreg
    except ImportError:
        return ""
    found = []
    for hive, name in ((winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")):
        try:
            with winreg.OpenKey(hive, LAYERS) as key:
                found.append(f"{name}: {winreg.QueryValueEx(key, str(exe))[0].strip()}")
        except OSError:
            pass
    return "; ".join(found)


def dos_path(native: str, drives: dict[str, str]) -> str:
    r"""\Device\HarddiskVolume5\dir\file as X:\dir\file, by the drives' devices; unchanged when no drive has it."""
    for device, letter in drives.items():
        if native.lower().startswith(device.lower() + "\\"):
            return letter + native[len(device):]
    return native


def describe_file(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        return {"path": str(path), "missing": True}
    return {"path": str(path), "sha256": sha256(path), "timestamp": pe_timestamp(path), "size": path.stat().st_size}


def describe_image(exe: Path, pid: int | None = None, bits: int | None = None, started: float | None = None) -> dict:
    """One process image as a provenance names it; the DLL beside it for Rome2.exe and live.exe."""
    exe = Path(exe)
    out = {"pid": pid, "image": describe_file(exe), "bits": bits,
           "started": datetime.datetime.fromtimestamp(started).isoformat(timespec="seconds") if started else None,
           "layer": layer(exe)}
    companion = COMPANION.get(exe.name.lower())
    out["dll"] = describe_file(exe.with_name(companion)) if companion else None
    return out


def sidecar(role: str, kind: str) -> str:
    return f"{role}_{SIDECARS[kind]}.json"


def write(folder: Path, role: str, name: str, processes: list[dict], kinds: list[str], stamp: str | None = None, **extra) -> list[Path]:
    """<role>_<name>.json and its dated copy <role>_<stamp>_<name>.json. name: provenance, rungs_provenance or
    profile_provenance (SIDECARS). kinds: the records it vouches for, by their SHA-256 now: a record written later
    by another run, or by hand, no longer matches and is not compared."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp = stamp or time.strftime("%Y%m%d_%H%M%S")
    records = {}
    for kind in kinds:
        record = folder / RECORD[kind].format(role=role)
        if record.is_file():
            records[record.name] = hashlib.sha256(record.read_bytes()).hexdigest()
    body = {"written": datetime.datetime.now().isoformat(timespec="seconds"), "processes": processes, "records": records, **extra}
    text = json.dumps(body, indent=2, ensure_ascii=False) + "\n"
    paths = [folder / f"{role}_{name}.json", folder / f"{role}_{stamp}_{name}.json"]
    for path in paths:
        path.write_text(text, encoding="utf-8", newline="\n")
    return paths


def read(records: Path, role: str, kind: str) -> dict | None:
    path = records / sidecar(role, kind)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _unvouched(records: Path, role: str, kind: str, found: dict) -> str | None:
    """Why the record of this kind is not the one the provenance was written for; None when it is."""
    name = RECORD[kind].format(role=role)
    want = (found.get("records") or {}).get(name)
    if want is None:
        return f"not compared: {sidecar(role, kind)} was not written for {name} (another run's record, or one written by hand)"
    path = records / name
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() != want:
        return f"not compared: {name} has changed since {sidecar(role, kind)} was written for it"
    return None


def _named(process: dict) -> str:
    image, dll = process.get("image") or {}, process.get("dll") or {}
    return f"{image.get('path', '?')}, DLL {(dll.get('sha256') or 'unknown')[:16]}"


def original_refusal(records: Path, kind: str) -> str | None:
    """None when the original's record of this kind is of the pinned 2023 build, else why it is not compared."""
    found = read(records, "original", kind)
    if found is None:
        return (f"not compared: the original game's record does not say which build it is of (no {sidecar('original', kind)}); "
                "record it with scripts/lift/run_original.py")
    processes = found.get("processes") or []
    if not processes:
        return (f"not compared: {sidecar('original', kind)} names no program (the watcher did not see it alive), so the record is "
                "not known to be of the pinned 2023 build")
    for p in processes:
        image, dll = p.get("image") or {}, p.get("dll") or {}
        where = str(image.get("path", "")).lower()
        if where.startswith(STEAM):
            return f"not compared: the original record is of {_named(p)}, the Steam install, not the pinned 2023 build"
        if image.get("sha256") != PINNED_EXE_SHA256 or dll.get("sha256") != PINNED_DLL_SHA256:
            return f"not compared: the original record is of {_named(p)}, not the pinned 2023 build"
    return launch_refusal(found, sidecar("original", kind)) or _unvouched(records, "original", kind, found)


def launch_refusal(found: dict, name: str) -> str | None:
    """Why an original record is not of a launch to the main menu, as its provenance's launch block says; None when it
    is, or when the provenance names no launch."""
    launch = found.get(LAUNCH)
    if launch is None:
        return None
    if not isinstance(launch, dict) or launch.get("mode") != REFERENCE_MODE:
        said = launch if not isinstance(launch, dict) else (
            (f"a {launch['mode']} launch" if launch.get("mode") else "a launch of no mode") + f" (run {launch.get('run') or '?'}; arguments "
            f"{' '.join(launch.get('arguments') or []) or 'none'}; switches {'; '.join(launch.get('switches') or []) or 'none'})")
        return (f"not compared: {name} says the original record is of {said}, not of a launch to the main menu, "
                "which the rungs compare")
    return None


def lifted_refusal(records: Path, kind: str, live: Path) -> str | None:
    """None when the lifted record of this kind is of the live.exe and lifted.dll in `live` (a checkout's
    generated/lifted/live), else why it is not compared."""
    exe, dll = live / "live.exe", live / "lifted.dll"
    if not (exe.is_file() and dll.is_file()):
        return f"not compared: no {exe} and {dll.name} to tie the lifted record to"
    found = read(records, "lifted", kind)
    if found is None:
        return f"not compared: the lifted run's record does not say which build it is of (no {sidecar('lifted', kind)})"
    processes = found.get("processes") or []
    if not processes:
        return f"not compared: {sidecar('lifted', kind)} names no program (the watcher did not see it alive)"
    want = (sha256(exe), sha256(dll))
    for p in processes:
        got = ((p.get("image") or {}).get("sha256"), (p.get("dll") or {}).get("sha256"))
        if got != want:
            return (f"not compared: the lifted record is of live.exe {(got[0] or '?')[:16]}, lifted.dll {(got[1] or '?')[:16]}, "
                    f"not this checkout's build (live.exe {want[0][:16]}, lifted.dll {want[1][:16]})")
    return _unvouched(records, "lifted", kind, found)


def refusal(records: Path, kind: str, live: Path | None) -> str | None:
    """The original's refusal, then the lifted one's (unless live is None: a lifted side with no watched record)."""
    return original_refusal(records, kind) or (lifted_refusal(records, kind, live) if live is not None else None)


def layer_note(records: Path, kind: str) -> str:
    """'; ...' when both sides' provenances name layers and they differ; '' otherwise. Never a refusal."""
    layers = []
    for role in ("original", "lifted"):
        found = read(records, role, kind) or {}
        layers.append(sorted({p.get("layer") or "none" for p in found.get("processes") or []}))
    if all(layers) and layers[0] != layers[1]:
        return f"; the two ran under different compatibility layers (original: {', '.join(layers[0])}; lifted: {', '.join(layers[1])})"
    return ""


def processes_of(paths: dict[int, tuple[str, int | None, float | None]]) -> list[dict]:
    """describe_image for each pid -> (image path, bits, start time) a watcher saw."""
    return [describe_image(Path(path), pid, bits, started) for pid, (path, bits, started) in sorted(paths.items()) if path]
