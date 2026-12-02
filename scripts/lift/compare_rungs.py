"""Comparisons for the live-run rungs that have no Direct3D record: VFS, window and menu.

    python scripts/lift/compare_rungs.py [--records <dir>] [--run-log <last_run.txt>]   each rung's comparison, as milestones.py takes it
    python scripts/lift/compare_rungs.py --data-files <role>_files.txt                  the data files a record's process opened, in order

Each comparison takes a record of the original game watched from outside and the same kind of record of a lifted
run, and passes when the two are the same. The records are in generated/lifted/d3d_watch/ (or --records), beside the
Direct3D ones:

  vfs     Two records, and both must be the same.
          <role>_mods.log.txt: a copy of the file the game writes while its VFS looks at the packs, made after the
          run by scripts/lift/watch_rungs.py (`vfs-log`). 0x11303e70, called for each pack file, writes its name and
          what was decided about it ("\\tthis is a RELEASE pack", "\\tthis pack is of the original game packs;
          accepting it", strings at 0x1189c044 to 0x1189c208) to mods.log.txt in the folder 0x10120d90(3) names:
          SHGetFolderPathW(CSIDL_APPDATA | CSIDL_FLAG_CREATE, 0x801a, call at 0x101018c0 in 0x101016c0), then "The
          Creative Assembly\\", the game's folder and "logs" (seen: <profile>\\The Creative Assembly\\Rome2\\logs\\ for
          live.exe's --profile). The first call of a run starts the file anew (the flag at 0x120351c4). Compared line
          for line. Packs the game takes as mods, or finds suspicious, get lines that depend on the command line and
          on what the registry says of the last run (HKCU\\Software\\The Creative Assembly\\...): an install with mods
          gives another file than one without.
          <role>_files.txt, written by the monitor of scripts/lift/watch_game.py (`wait`, also `wait --exe live.exe`):
          the files the process asked to open in its first --files-seconds (600), from Windows' event tracing
          (Microsoft-Windows-Kernel-File, event 12). Compared: the order in which each .pack file of the game's data
          folder is opened for the first time. A path is taken from its last folder named "data" (data\\x.pack), so
          the original's paths, relative to Rome2.exe's folder, and the lifted run's, under the game folder named by
          --game-dir, read alike. Later opens of a pack, other files and threads are left out (the record keeps them).
          The records hold no time, so the list is not cut at the game's "Finished VFS load_release" line; 0x11303e70
          opens every pack it is called for, so the first opens of the packs the VFS looks at are all in a record
          that covers the VFS's start. A run whose game folder is reached through a junction (a lane's worktree:
          <checkout>\\Total War Rome II, a junction to the canonical install) has lines a run from the folder itself
          has not: an open there is two lines, the junction's path and then the target's, and an attribute query
          (GetFileAttributes) one line, the junction's path, where on a real folder it is none (measured 2026-12-01
          with a probe of this machine, three times each). The lifted run's first line for data\\boot.pack is such
          a query, GetFileAttributesA("data\\boot.pack") by 0x100ff880 called at 0x1011ff3c, so the order differs
          from the original's record, made in X:\\decompilation\\Total War Rome II itself, at that file. A lifted
          record for this rung is made from the checkout's game mirror instead (scripts/lift/game_mirror.py: real
          folders and hard links to the game folder's files; watch_lifted.py --game-mirror), whose paths hold no
          reparse point.
  window  <role>_windows.txt, written by scripts/lift/watch_rungs.py (`watch --windows`): the program's top-level
          windows as the window manager describes them to another program. Compared: each window's first state, in
          the order the windows were first seen: class, class style, style without WS_VISIBLE, extended style, the
          sizes of the window and of its client area on the screen, its DPI awareness (a program Windows scales shows
          larger than it asked) and its text. Left out: where the window is, the screen's DPI, and whether it is
          shown or minimised (what a look 20 ms later can see changed), and the default IME windows Windows makes for
          every thread that has a window (classes "IME" and "MSCTFIME UI"). A window the program changes within the
          first look's 20 ms is compared as changed. live.exe runs the game with --profile, a folder standing for the
          user's application data, so the two can read different preferences, a window size among them.
  menu    the game's log through its "TIME TO FIRST FRAME" banner: original_log.txt, written by watch_rungs.py
          (`watch --log`), the messages the original sends to OutputDebugString; and, for the lifted run, the same
          messages as the runner prints them in its run log (last_run.txt): "guest: " and the text, for each call of
          OutputDebugStringA or OutputDebugStringW (port/lifted_live/live_main.c, their shims). Both are joined into
          text and cut into lines, empty lines left out, and compared line for line. Masked first, as numbers that
          are times or memory: what the formats of empire.retail.dll's section timer (0x112dcaf0: "%s: Done %s
          (%dms delta, %dms total, %dMB allocated total, %d bytes delta allocated, total UniStrings:%d)" at
          0x118989d0, its second half at 0x11898970), the banner (0x100ec5c0: "TIME TO FIRST FRAME: " at 0x11740196,
          a number and "seconds") and " : duration %dms" (0x11741f9c) put there. Left out: the report of the ten
          slowest sections (0x112dcee0: "%s: Top %d took %d ms (%.1f%%)" at 0x11898a3c, "  %d: %s, %d ms (%.1f%%)"
          at 0x11898a5c and 0x11898a78), which is in the order of their times.
          One rule, STEAM_API_RULE, by the owner's decision of 2026-12-01: the two lines steam_api.dll itself prints
          when SteamAPI_Init fails are left out of the original's log, and nothing else. They are one message,
          "[S_API FAIL] SteamAPI_Init() failed; no appID found.\nEither launch the game from Steam, or put the file
          steam_appid.txt containing the correct appID in your game folder.\n", whose text is in the game folder's
          steam_api.dll (SHA-256 d99d4257..., file offset 0x1cdf0) and in neither Rome2.exe nor empire.retail.dll;
          live.exe's SteamAPI_Init shim prints nothing (docs/live_import_policy.md). The rule takes out only the two
          lines as the pair appears, each the whole compared line exactly, one right after the other; a line of the
          pair alone, a line holding more than one of them, and any line of the lifted run stay. The comparison says
          how many lines it left out and where.

  gfx     not a rung of its own: a condition the adapter and device rungs report beside their Direct3D records
          (milestones.py). <role>_gfx.log.txt, copied by watch_rungs.py vfs-log: the game's own account of the adapter
          it found and the settings it chose, which it writes to logs\\gfx.log.txt in its profile folder. The lines
          are the image's format strings filled in: 'device_description = "%s"' at 0x118be5cc (referenced at
          0x1142b184), 'vendor_id = 0x%x' at 0x118be5e8 (0x1142b1d3), 'final_quality = %d' at 0x118be734 (0x1142baa6),
          'sixty_four_bit_OS = %s' at 0x118bea0c (0x114262c6). Compared line for line.

What live.exe answers otherwise than the original's Windows and DLLs did, on purpose, and what each answer does to
these rungs: docs/live_import_policy.md.

entry_point is not compared here: what can be seen of the original from outside (its file opens, its windows, its
log, its Direct3D calls) does not tell where DLL init ends and entry_point begins. It is compared from inside, by
scripts/lift/compare_orig.py --entry, whose result milestones.py reads.

A comparison that lacks a record says "not compared:" and which. So does one whose record is not known to be of the
pinned 2023 build, or (for a watched lifted record) of this checkout's live.exe and lifted.dll: each record has a
provenance beside it (scripts/lift/provenance.py), and the checks take `live`, the folder of the build the lifted
records must be of (milestones.py and main(): the checkout's generated/lifted/live). The menu's lifted side is the
checkout's own run log and needs none. scripts/lift/watch_rungs.py says what each collector does to the watched
program.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import provenance

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "generated" / "lifted" / "d3d_watch"
LIVE = ROOT / "generated" / "lifted" / "live"
RUN_LOG = LIVE / "last_run.txt"
WATCHED = (("original", "the original game"), ("lifted", "the lifted run"))
WATCH_FILES = "python scripts/lift/watch_game.py wait"
WATCH_RUNGS = "python scripts/lift/watch_rungs.py watch"
VFS_LOG = "python scripts/lift/watch_rungs.py vfs-log"

# --- the game's log --------------------------------------------------------------------------------------------

GUEST = "guest: "  # live_main.c prints this before the text of each OutputDebugStringA/W call, and no line end of its own
RUNNER_STDERR = re.compile(r"^(?:live: |guest MessageBox[AW] \[)", re.M)  # lines of the runner's own on stderr, among the guest's
MENU_MARKER = "***  TIME TO FIRST FRAME: "
VFS_MARKER = "PRE_DB_APP_INIT: Done Finished VFS load_release"
MASKS = (re.compile(r"-?\d+(?=ms delta|ms total|MB allocated total| bytes delta allocated|seconds$|ms$)"),
         re.compile(r"(?<=total UniStrings:)\d+"))
REPORT = re.compile(r"^(?:.*: Top \d+ took \d+ ms \(|\s*\d+: .*, \d+ ms \(\d+\.\d%\))")  # 0x112dcee0's lines, ranked by time
# The menu rung's one rule (module text, menu): steam_api.dll's own message, the two lines as the pair appears in the
# original's log, left out by the owner's decision of 2026-12-01.
STEAM_API_RULE = "steam_api.dll's own message (the owner's decision of 2026-12-01)"
STEAM_API_LINES = ("[S_API FAIL] SteamAPI_Init() failed; no appID found.",
                   "Either launch the game from Steam, or put the file steam_appid.txt containing the correct appID in your game folder.")


def escape(message: str) -> str:
    """A message as one line of a <role>_log.txt."""
    return message.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def unescape(line: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r"}.get(m.group(1), m.group(1)), line)


def guest_messages(run_log: str) -> list[str]:
    """The messages the lifted game passed to OutputDebugStringA/W, in order, from a run log. The runner writes them to
    stderr, which build_live.py puts after its stdout; a line of the runner's own there ends the message before it."""
    start = run_log.find(GUEST)
    if start < 0:
        return []
    out = []
    for piece in run_log[start + len(GUEST):].split(GUEST):
        own = RUNNER_STDERR.search(piece)
        out.append(piece[:own.start()] if own else piece)
    return out


def read_messages(path: Path) -> list[str]:
    return [unescape(line) for line in path.read_text(encoding="utf-8", errors="replace").split("\n")[:-1]]


def log_lines(messages: list[str]) -> list[str]:
    """The log as compared: the messages joined and cut into lines, empty lines and the slowest-sections report left
    out, times and memory masked."""
    out = []
    for text in "".join(messages).split("\n"):
        text = text.strip()
        if text and not REPORT.match(text):
            for mask in MASKS:
                text = mask.sub("#", text)
            out.append(text)
    return out


def through(lines: list[str], marker: str) -> list[str] | None:
    """The lines through the first that begins with the marker; None without one."""
    for i, text in enumerate(lines):
        if text.startswith(marker):
            return lines[:i + 1]
    return None


def leave_out_steam_api(lines: list[str]) -> tuple[list[str], list[int]]:
    """STEAM_API_RULE: lines without each occurrence of the pair STEAM_API_LINES, the two lines one right after the
    other and each exactly a line of `lines`; and the indices in `lines` of the lines left out. Nothing else is left
    out: a line of the pair alone stays, and so does a line that only holds one of them."""
    out, gone, i, n = [], [], 0, len(STEAM_API_LINES)
    while i < len(lines):
        if tuple(lines[i:i + n]) == STEAM_API_LINES:
            gone += range(i, i + n)
            i += n
            continue
        out.append(lines[i])
        i += 1
    return out, gone

def steam_api_note(gone: list[int]) -> str:
    """What STEAM_API_RULE left out of the original's log, for the comparison's text ("" when nothing)."""
    if not gone:
        return ""
    where = ", ".join(f"{gone[k] + 1:,}-{gone[k + 1] + 1:,}" for k in range(0, len(gone), len(STEAM_API_LINES)))
    return (f"; left out of the original's log by the rule \"{STEAM_API_RULE}\": {len(gone):,} lines "
            f"({len(gone) // len(STEAM_API_LINES):,} time(s) the pair \"{STEAM_API_LINES[0]}\" and its second line, at its compared lines {where})")

def first_difference(a: list[str], b: list[str]) -> int:
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def at(items: list[str], i: int) -> str:
    return items[i] if i < len(items) else "(no more)"


def log_check(records: Path, run_log: str, live: Path | None = None, marker: str = MENU_MARKER) -> tuple[bool, str]:
    """The menu rung: the original's log through the marker line against the lifted run's (the run log: no watched
    record of the lifted side, so `live` is not needed)."""
    original = records / "original_log.txt"
    if not original.is_file():
        return False, f"not compared: no record of the original game's log (original_log.txt); to record one: {WATCH_RUNGS} --log"
    refused = provenance.original_refusal(records, "log")
    if refused:
        return False, refused
    parts = {"the original game (original_log.txt)": through(log_lines(read_messages(original)), marker),
             "the lifted run (its run log)": through(log_lines(guest_messages(run_log)), marker)}
    unmarked = [whose for whose, lines in parts.items() if lines is None]
    if unmarked:
        return False, f"not compared: no \"{marker.strip()}\" line in the log of {' or of '.join(unmarked)}"
    x, y = parts.values()
    x, gone = leave_out_steam_api(x)  # the original's side only (module text, menu)
    text = f"the game's log through the first \"{marker.strip()}\" line: {len(y):,} lines of the lifted run against the original's {len(x):,}, "
    if x == y:
        return True, text + "the same" + steam_api_note(gone)
    i = first_difference(x, y)
    return False, text + f"the same for {i:,} lines, then original: {at(x, i)[:160]} | lifted: {at(y, i)[:160]}" + steam_api_note(gone)


# --- the files opened ------------------------------------------------------------------------------------------

def data_path(path: str) -> str | None:
    """A file of a record as from the game's data folder (data\\x.pack), lower case; None for one outside a folder named data."""
    path = "\\" + path.replace("/", "\\").lower()
    cut = path.rfind("\\data\\")
    return path[cut + 1:] if cut >= 0 else None


def data_files(lines: list[str]) -> list[str]:
    """The files under a data folder a record's process opened, each at its first open, in order. lines: a
    <role>_files.txt, "<thread> <path>"."""
    seen: dict[str, None] = {}
    for text in lines:
        name = data_path(text.partition(" ")[2])
        if name:
            seen.setdefault(name)
    return list(seen)


def vfs_check(records: Path, run_log: str = "", live: Path | None = LIVE) -> tuple[bool, str]:
    """The VFS rung: the game's own account of the packs it looked at (mods.log.txt), and the order in which the
    process first opened the data folder's .pack files. Both must be the same."""
    needed = [(records / f"{name}_{kind}.txt", f"{what} {who} ({name}_{kind}.txt)", how + (" --exe live.exe" if name == "lifted" else ""))
              for kind, what, how in (("mods.log", "copy of the mods.log.txt of", f"after a run: {VFS_LOG}"),
                                      ("files", "record of the files opened by", WATCH_FILES))
              for name, who in WATCHED]
    missing = [f"{whose}; to make one, {how}" for path, whose, how in needed if not path.is_file()]
    if missing:
        return False, "not compared: no " + "; no ".join(missing)
    refused = provenance.refusal(records, "mods.log", live) or provenance.refusal(records, "files", live)
    if refused:
        return False, refused
    mods = [path.read_text(encoding="utf-8", errors="replace").splitlines() for path, _, _ in needed[:2]]
    packs = [[f for f in data_files(path.read_text(encoding="utf-8", errors="replace").splitlines()) if f.endswith(".pack")]
             for path, _, _ in needed[2:]]
    empty = [whose for (_, whose, _), lines in zip(needed, mods + packs) if not lines]
    if empty:
        return False, f"not compared: nothing in the {' or in the '.join(empty)}"
    said = []
    for (x, y), what, unit in ((mods, "the game's mods.log.txt", "lines"), (packs, "the first opens of the data folder's .pack files", "files")):
        text = f"{what}: {len(y):,} {unit} of the lifted run against the original's {len(x):,}, "
        if x == y:
            said.append(text + "the same")
            continue
        i = first_difference(x, y)
        said.append(text + f"the same for {i:,}, then original: {at(x, i)[:120]} | lifted: {at(y, i)[:120]}"
                    + ("; the shorter is the beginning of the other" if i == min(len(x), len(y)) else ""))
    return mods[0] == mods[1] and packs[0] == packs[1], "; ".join(said) + provenance.layer_note(records, "files")


# --- the windows -----------------------------------------------------------------------------------------------

SYSTEM_CLASSES = {"IME", "MSCTFIME UI"}  # default IME windows: Windows makes one for each thread that has a window
WS_VISIBLE = 0x10000000
COMPARED = ("class", "classstyle", "style", "exstyle", "window", "client", "dpiawareness", "title")


# A state line of scripts/lift/watch_rungs.py's describe(). A class name and a title can hold spaces (the lifted run's
# window class is "ROME 2", a text input class "MSCTFIME UI"), so the fields are taken by their names, in their order.
STATE = re.compile(r"class=(?P<class>.*?) classstyle=(?P<classstyle>\S*) style=(?P<style>\S*) exstyle=(?P<exstyle>\S*) pos=(?P<pos>\S*) "
                   r"window=(?P<window>\S*) client=(?P<client>\S*) dpiawareness=(?P<dpiawareness>\S*) dpi=(?P<dpi>\S*) "
                   r"visible=(?P<visible>\S*) iconic=(?P<iconic>\S*) title=(?P<title>.*)")


def window_state(text: str) -> dict[str, str]:
    """A state line's fields by name; {} for a line that is not one."""
    found = STATE.fullmatch(text)
    return found.groupdict() if found else {}


def first_windows(lines: list[str]) -> list[str]:
    """Each window's first state, in the order the windows were first seen, as compared (COMPARED), the program's own
    windows only. lines: a <role>_windows.txt, "<window> <state>" or "<window> gone"."""
    out, seen = [], set()
    for text in lines:
        number, _, rest = text.partition(" ")
        if number in seen or rest == "gone":
            continue
        seen.add(number)
        state = window_state(rest)
        if not state:
            out.append(f"unread: {rest}")  # kept, so that a record in another form differs rather than passes
            continue
        if state["class"] in SYSTEM_CLASSES:
            continue
        state["style"] = f"{int(state.get('style', '0'), 16) & ~WS_VISIBLE:#010x}"
        out.append(" ".join(f"{key}={state.get(key, '')}" for key in COMPARED))
    return out


def window_check(records: Path, run_log: str = "", live: Path | None = LIVE) -> tuple[bool, str]:
    """The window rung: the program's windows as first seen."""
    paths = [(records / f"{name}_windows.txt", f"{who} ({name}_windows.txt)") for name, who in WATCHED]
    missing = [whose for path, whose in paths if not path.is_file()]
    if missing:
        return False, f"not compared: no record of the windows of {' or of '.join(missing)}; to record one: {WATCH_RUNGS} --windows"
    refused = provenance.refusal(records, "windows", live)
    if refused:
        return False, refused
    x, y = (first_windows(path.read_text(encoding="utf-8", errors="replace").splitlines()) for path, _ in paths)
    empty = [whose for (_, whose), seen in zip(paths, (x, y)) if not seen]
    if empty:
        return False, f"not compared: no window of the program in the record of {' or of '.join(empty)}"
    text = f"the program's windows as first seen: {len(y)} in the lifted run against the original's {len(x)}, "
    note = provenance.layer_note(records, "windows")
    if x == y:
        return True, text + "the same" + note
    i = first_difference(x, y)
    return False, text + f"the same for {i}, then original: {at(x, i)} | lifted: {at(y, i)}" + note


def gfx_check(records: Path, run_log: str = "", live: Path | None = LIVE) -> tuple[bool, str]:
    """The game's own gfx.log.txt of both sides, line for line (see the module text, gfx)."""
    paths = [(records / f"{name}_gfx.log.txt", f"{who} ({name}_gfx.log.txt)") for name, who in WATCHED]
    missing = [f"{whose}; to make one, after a run: {VFS_LOG}" + (" --exe live.exe" if name == "lifted" else "")
               for (path, whose), (name, _) in zip(paths, WATCHED) if not path.is_file()]
    if missing:
        return False, "not compared: no copy of the gfx.log.txt of " + "; no copy of the gfx.log.txt of ".join(missing)
    refused = provenance.refusal(records, "gfx.log", live)
    if refused:
        return False, refused
    x, y = (path.read_text(encoding="utf-8", errors="replace").splitlines() for path, _ in paths)
    text = f"the game's gfx.log.txt: {len(y)} lines of the lifted run against the original's {len(x)}, "
    if x == y:
        return True, text + "the same"
    i = first_difference(x, y)
    return False, text + f"the same for {i}, then original: {at(x, i)[:160]} | lifted: {at(y, i)[:160]}"


CHECKS = {"vfs": vfs_check, "window": window_check, "menu": log_check}
CONDITIONS = {"gfx": gfx_check}  # printed by main() and reported beside the adapter and device rungs, never a rung of their own


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--records", type=Path, default=RECORDS, help="folder of the watched records")
    ap.add_argument("--run-log", type=Path, default=RUN_LOG, help="the lifted run's log (build_live.py --run writes last_run.txt)")
    ap.add_argument("--live", type=Path, default=LIVE, help="the build the lifted records must be of (default this checkout's generated/lifted/live)")
    ap.add_argument("--data-files", type=Path, help="print the data files this <role>_files.txt's process opened, at their first open")
    args = ap.parse_args(argv)
    if args.data_files:
        print("\n".join(data_files(args.data_files.read_text(encoding="utf-8", errors="replace").splitlines())))
        return 0
    run_log = args.run_log.read_text(encoding="utf-8", errors="replace") if args.run_log.is_file() else ""
    passed = True
    for key, check in {**CHECKS, **CONDITIONS}.items():
        ok, text = check(args.records, run_log, args.live)
        passed &= ok
        print(f"{key:12s} {'same' if ok else '-   '}  {text}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
