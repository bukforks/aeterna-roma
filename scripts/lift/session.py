"""One scripted session of the lifted build, a battle played to its end and the game's own quit, and its check.

    python scripts/lift/session.py run <label> [--route ROUTE] [--limit S] [--lock-wait S] [--exclusive] [--dry-run]
    python scripts/lift/session.py check <run folder or run.txt> [--route ROUTE]
    python scripts/lift/session.py routes

run: a session as battle_ticks.py run makes a run (scripts/lift/battle_ticks.py: a fresh copy of the build's profile
with the route's switches in scripts\\user.script.txt, this checkout's lock and a live-run slot, live.exe with
--max-insns 0 and a wall-clock limit, its output written as it comes to generated/lifted/battle_ticks/<label>/run.txt,
the stall watch with guest thread dumps, summary.json). The route gives the start-up mode, the switches and live.exe's
scripted input (--input): its steps, each a few events at frames counted from a line the game logs (on:TEXT), with
where each position comes from. --dry-run prints battle_ticks.py's command line and runs nothing. The live-run slot
is a shared one, as battle_ticks.py run's is (a functional session may share the machine with other ordinary runs);
--exclusive hands battle_ticks.py --exclusive, the machine to the session alone, for a session whose times are a
speed figure.

check: the route's markers in the run's log, each after the one before (the runner's lines: probe first hits of
port/lifted_live/probes.tsv and the quit lines of scripts/lift/gameplay_ladder.py), no STOP line, no WM_CLOSE for the
game's window (none is scripted: the quit is the game's own), and live.exe's exit code 0 (summary.json beside the log,
when it is the record of that log), with the battle phases the route names among summary.json's (the sync logs'
MANAGER::set_battle_phase entries). Exit 0 when the session is whole, 1 when not. The game's own log lines are no
markers: live.exe prints them on stderr, which the run log holds after all of stdout; an on: entry's runner line
("[input] on:TEXT came at frame N") is printed on stdout when the line comes.

frontend_pydna (the default): the whole session. The front end comes up (FrontendScreenTransition, probe 0x11056dba);
Battles > Historical Battle > Pydna > Start Battle; the battle as in pydna_concede, its frames counted from the
game's "Imposter quality" line, which the battle's loading logs and the front end does not (m_fe_battle; m_fe_hist and
m_fe_tick have none); End Battle on the defeat panel brings up the results screen, whose Continue goes back to the
front end; its exit icon and the tick of its quit dialog end the game. Continue taken on the results screen is the
LoadingScreenDismissed event (probe 0x110c986c, at the click in m_fe_sess; no other run on disk has it, m_fe_battle
not clicking Continue), and the front end's Quit taken after the battle (probe 0x11049c35: 0x11049b70 goes on to build
the front end's quit dialog; the battle's concede dialog is built by 0x11211180, m_sess2: 11049c35=0) is the marker of
the front end again. m_fe_sess (716c6b1): session: whole in 522 s, the front end at 137.6 s, the battle's loading line
at frame 1854, conflict 378.0 s, Complete 445.7 s (phases 7, C, D at ticks 279, 649, 740), Continue at frame 2858,
the Historical Battles screen again by frame 3000, the front end's Quit at 515.0 s, DestroyWindow at frame 3459.

pydna_concede (battle start-up mode, no front end): the Pydna battle, Start Battle, the opening cinematic skipped, the
Game Menu from the HUD, Concede Defeat and its tick (phases C then D, Complete, in the sync log), End Battle on the
defeat panel, after which the game destroys its window and quits (PostQuitMessage(0), entry_point returns 0, process
exit code 0). The start-up mode loads no front end (m_sess2: 11056dba=0), so it is a battle-to-exit route, not the
front end-battle-front end session. Its frames are counted from the run's start: after its TIME TO FIRST FRAME banner
the game logs no line in the battle (m_concede5) for an on: entry to wait for.

pydna_ai (battle_logger start-up mode, no front end, no input): the Pydna battle with both sides computer players; it
goes into its conflict phase by itself and is fought to the end (phases 8 VictoryCountdown, B, C and D), and
force_exit_after_battle then ends the game the same way (m_logger: 1931 s).

campaign_battle (campaign_load of the t2_end_turn autosave, the profile of that run: generated/lifted/battle_ticks/
t2_end_turn, --profile-from): a battle of the campaign fought and back. The army is selected and Velathri attacked
(GarrisonAttackedEvent, probe 0x10985b48); a second right-click from next to it gives the PendingBattle (0x107897fb)
and the pre-battle panel, whose Attack is taken (0x110e9f04: the panel's listener past its button_attack test,
before its button_autoresolve one); the battle loads ("Imposter quality"), the attacker's weather dialog is passed
(Start deployment), the battle started, conceded and ended from the defeat panel as above (phases C and D in the sync
log). End Battle leads through a loading screen with the battle's results to the campaign, loaded again (LoadingGame,
WorldCreated and FirstTickAfterWorldCreated a second time: cb6_route), with a results panel, which the route
dismisses. The route's last marker is the campaign tick passing BattleCompleted on (0x10753e83, reached only from the
tick 0x106c38f0: scripts/test_live_probes.py; not with the panel up in cb6_route). The run stops 90 s after that
(--stop-after), so it has no quit markers. cb7_route (08e6743): session: whole in 980 s, the first tick at 276.5 s,
PendingBattle 328.1 s, Attack 342.3 s, the battle's loading line at frame 516, conflict 508.9 s, the quit dialog
542.5 s (phases 7, C, D at ticks 326, 700, 791), the results panel's tick at frame 1520, BattleCompleted 889.0 s, the
campaign map up at the last frame.

campaign_save (campaign start-up mode, main_rome): a save made through the game's own menus. The Game Menu's Save
(0x111ce540's button_save branch) opens ui\\Campaign UI\\load-save_game in save mode; the name box is cleared with
backspaces and the name typed with scripted keys (WM_KEYDOWN; the game's TranslateMessage makes the WM_CHAR its window
procedure 0x100ed860 hands to 0x100d6580); the panel's OK (probe 0x111ce72d) saves (SavingGame, probe 0x107e6da0) into save_games of the run's
profile, named after the box. The run ends 40 s after SavingGame (--stop-after). cs3_save, the same steps with RETURN for
the OK: csave.save, 6780888 bytes, SavingGame at 548.3 s.

frontend_load (front_end start-up mode, from a copy of the profile of the run labelled manual_save, battle_ticks.py
--profile-from): that save loaded through the front end. The Campaigns panel's Load Campaign opens the Load Campaign
screen (its list: the copy's saves); the save's row, then Load (the LoadGame callback 0x1125f440's button_load branch,
probe 0x1125f65e); LoadingGame (probe 0x107e4301) and the loaded world's first tick (probe 0x106c3a92). The run ends
20 s after that tick. A front-end run that loads nothing has neither LoadingGame nor a first tick (m_fe_sess).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import battle_ticks  # noqa: E402
import gameplay_ladder  # noqa: E402


@dataclass(frozen=True)
class Step:
    name: str
    events: tuple[str, ...]  # live.exe --input events, in order (live_input.c INP_USAGE)
    source: str              # where the positions and frames come from


@dataclass(frozen=True)
class Marker:
    name: str
    pattern: str             # a regular expression on the run's log (not anchored: see gameplay_ladder.py)


@dataclass(frozen=True)
class Route:
    about: str
    mode: str
    mode_arg: str | None
    force_exit: bool
    ticks: int | None
    steps: tuple[Step, ...]
    markers: tuple[Marker, ...]
    limit: float             # live.exe --max-seconds
    stall: float
    screenshots: str = ""
    phases: tuple[str, ...] = ()  # battle phases (battle_ticks.PHASES, by value) summary.json must list
    profile_from: str | None = None  # battle_ticks.py --profile-from: the run whose profile (its saves) the run starts from
    stop_after: str | None = None    # live.exe --stop-after SPEC[+S]: the run's end once it has shown what it is for
    last_frame: bool = False         # battle_ticks.py --last-frame


probe = gameplay_ladder.probe
QUIT_MARKERS = tuple(Marker(name, pattern) for name, pattern in zip(
    ("PostQuitMessage(0)", "entry_point returned 0", "DLL_PROCESS_DETACH", "process exit code 0"), gameplay_ladder.QUIT))

CLIENT = "@3840x2160"  # the positions are those of a 3840x2160 client area, the screenshots' size (live.exe scales them)
DESTROY = Marker("DestroyWindow", r"\[wm\] DestroyWindow of the game's window called from [0-9a-f]{8} ")
# The battle's steps from Start Battle to End Battle, frames counted from the line the route waits for before them;
# pydna_concede's frames less 100 (the run's start there, the "Imposter quality" line in frontend_pydna).
CONCEDE = (
    Step("start battle", (f"300:click:1920,147{CLIENT}", f"350:click:1920,147{CLIENT}"),
         "the deployment screen's Start Battle bar (m_esc frame_380); twice, since m_esc2 and m_concede2 lost the "
         "click at 400 (their runs had 8 and 20 frames made in the background, the others none; why is not "
         "established), and a click in the opening cinematic leaves it playing (m_concede3 frame_470)"),
    Step("skip the cinematic", ("440:key:ESCAPE",), "ESC skips the opening cinematic (m_esc; m_concede3 frame_580)"),
    Step("game menu", (f"500:click:22,20{CLIENT}",),
         "the laurel, first of the HUD's four buttons at the top left (m_concede3 frame_650), opens the Game Menu "
         "(m_concede4 frame_630); ESC 80 frames after the skip did not (m_concede3 frame_650)"),
    Step("concede", (f"570:click:1920,853{CLIENT}",),
         "Concede Defeat, the Game Menu's third button (m_esc2 frame_590); the quit dialog builder 0x11211180 runs "
         "(m_concede4)"),
    Step("confirm", (f"640:click:1882,1036{CLIENT}",),
         "the tick of the dialog \"You are about to quit this battle.  Are you sure?\" (m_concede4 frame_700); phase C "
         "and probe 102224d8 follow (m_concede5)"),
    Step("end battle", (f"730:click:1920,1106{CLIENT}",),
         "End Battle on the Decisive Defeat panel (m_concede5 frame_1990, m_fe_battle frame_2500)"),
)


def shifted(steps: tuple[Step, ...], by: int) -> tuple[Step, ...]:
    """The steps with each event's frame moved by `by` (on: entries have none)."""
    def move(event: str) -> str:
        frame, sep, rest = event.partition(":")
        return f"{int(frame) + by}{sep}{rest}" if frame.isdigit() else event
    return tuple(Step(s.name, tuple(move(e) for e in s.events), s.source) for s in steps)


ROUTES: dict[str, Route] = {
    "frontend_pydna": Route(
        about="the whole session: the front end, Battles > Historical Battle > Pydna, the battle conceded and ended, the "
              "results screen, back to the front end, and the game ended by the front end's Quit",
        mode="front_end", mode_arg=None, force_exit=False, ticks=8000,
        steps=(
            Step("battles menu", ("on:TIME TO FIRST FRAME", f"250:move:35,985{CLIENT}", f"290:move:150,964{CLIENT}"),
                 "the crossed swords, second of the front end's round buttons at the left: hovering opens its Battles "
                 "panel (m_rec_quit frame_300); the mouse then goes into the panel (m_fe_hist)"),
            Step("historical battle", (f"310:click:220,964{CLIENT}",),
                 "Historical Battle, the panel's first entry (m_rec_quit frame_300); the Historical Battles map follows "
                 "(m_fe_hist frame_360)"),
            Step("pydna", (f"450:click:2034,1182{CLIENT}",),
                 "Pydna's crossed swords on the map (m_fe_hist frame_850); its panel opens (m_fe_pydna2 frame_700)"),
            Step("start", (f"600:click:1793,1363{CLIENT}",),
                 "the panel's Start Battle, difficulty Normal (m_fe_pydna2 frame_700); the battle's slides play, then "
                 "it loads (m_fe_battle frame_1040)"),
            Step("battle loading", ("on:Imposter quality",),
                 "the line the battle's loading logs (m_fe_battle: at frame 1849, the conflict probe 304 frames "
                 "later); the steps below count from it"),
            *CONCEDE,
            Step("continue", (f"1000:click:1920,1456{CLIENT}", f"1100:click:1920,1456{CLIENT}"),
                 "Continue on the results screen that End Battle brings up (m_fe_battle frame_3500; up from about 120 "
                 "frames after End Battle, which leaves it up when not clicked); twice against a lost click (m_fe_sess "
                 "took the first, at frame 2858, and showed the Historical Battles screen at frame_3000)"),
            Step("front end's quit", tuple(e for f in (1500, 2000, 2700, 3600, 5000) for e in (
                f"{f}:click:32,2115{CLIENT}", f"{f + 100}:click:1882,1177{CLIENT}")),
                 "the front end's exit icon at the bottom left and its quit dialog's tick (m_fe_exit, m_fe_tick: the "
                 "game quits; m_fe_sess frame_3400: the dialog over the Historical Battles screen); in pairs at several "
                 "frames, since how long the front end takes to come back may vary (m_fe_sess: the first pair, frames "
                 "3358 and 3458, ended the game); the icon does nothing on the results screen (m_fe_battle)"),
        ),
        markers=(
            Marker("front end", probe(0x11056DBA)),
            Marker("conflict", probe(0x1018583F)),
            Marker("quit dialog", probe(0x11211180)),
            Marker("battle over", probe(0x102224D8, 0x10222516)),
            Marker("results dismissed", probe(0x110C986C)),
            Marker("front end again: its Quit", probe(0x11049C35)),
            DESTROY,
            *QUIT_MARKERS,
        ),
        limit=1800, stall=600, screenshots="2100,2560,2800,3000,3400", phases=("7", "C", "D")),
    "pydna_concede": Route(
        about="the Pydna battle (battle start-up mode) started, conceded in its conflict phase, ended from the defeat panel; "
              "the game then quits by itself (no front end: the start-up mode never loaded one)",
        mode="battle", mode_arg=None, force_exit=False, ticks=8000,
        steps=shifted(CONCEDE, 100),
        markers=(
            Marker("conflict", probe(0x1018583F)),
            Marker("quit dialog", probe(0x11211180)),
            Marker("battle over", probe(0x102224D8, 0x10222516)),
            DESTROY,
            *QUIT_MARKERS,
        ),
        limit=1200, stall=600, screenshots="380,470,630,700,800", phases=("C", "D")),
    "pydna_ai": Route(
        about="the Pydna battle with both sides computer players (battle_logger start-up mode, its words 0 false and the "
              "battle), no input: fought to its end, then force_exit_after_battle ends the game",
        mode="battle_logger", mode_arg=None, force_exit=True, ticks=30000,
        steps=(),
        markers=(
            Marker("conflict", probe(0x1018583F)),
            Marker("victory countdown", probe(0x102224C1)),
            Marker("battle over", probe(0x102224D8, 0x10222516)),
            DESTROY,
            *QUIT_MARKERS,
        ),
        # m_logger: 1930.9 s, conflict from tick 10, phase 8 at tick 3422, C and D at 3525-3526
        limit=3600, stall=900, screenshots="300,1000,2000,4000,8000,12000", phases=("8", "C", "D")),
    # The positions are those of the screenshots of lane p-cbattle's runs cb2_attack, cb3_battle, cb4_battle and
    # cb6_route (generated/lifted/battle_ticks/<run>/shots, onK+F: F frames after the K-th on: line came). No "battle
    # over" marker: the battle script's notifier 0x10222380 (probes 102224d8, 10222516) is not reached in this battle
    # (cb4_battle, cb6_route: 0 hits, with phases C and D in the sync log, D after End Battle at tick 806 in cb6); the
    # phases stand for the battle's end.
    "campaign_battle": Route(
        about="from the t2_end_turn autosave (campaign_load), the Roman army next to Velathri attacks it; the battle is "
              "fought (Attack on the pre-battle panel, not auto-resolve), conceded in its conflict phase and ended from "
              "the defeat panel; the results lead back to the campaign map, whose tick passes BattleCompleted on",
        mode="campaign_load", mode_arg="auto_save", force_exit=False, ticks=8000,
        steps=(
            Step("campaign map", ("on:TIME TO FIRST FRAME",),
                 "a campaign_load run logs it at the campaign map (cb2: frame 113, the first tick at 280.3 s)"),
            Step("select the army", (f"50:click:1635,680{CLIENT}",), "cb2 frame_on1+40: the army's general at (1635,680)"),
            Step("attack Velathri", (f"100:rclick:1510,405{CLIENT}", f"250:rclick:1510,405{CLIENT}"),
                 "cb2 frame_on1+108: the tooltip Velathri, Enemy minor settlement, Right-click to attack the settlement; "
                 "the first right-click is GarrisonAttackedEvent (cb2 303.968 s) and the army stops next to the settlement "
                 "(cb1_attack: no PendingBattle in 700 s after it); the second gives the PendingBattle (cb3 330.151 s, "
                 "cb4 326.522 s)"),
            Step("attack, not auto-resolve", (f"350:click:1948,2133{CLIENT}",),
                 "cb2 last_frame: the pre-battle panel's third button (crossed swords) at (1948,2133); 0x110e9f04 "
                 "(button_attack) at cb3 344.579 s, cb4 340.913 s"),
            Step("battle loading", ("on:Imposter quality",),
                 "the battle's loading logs it, the campaign's does not (cb3 frame 509, cb4 frame 520)"),
            Step("start deployment", (f"150:click:1920,1143{CLIENT}", f"210:click:1920,1143{CLIENT}"),
                 "cb3 frame_on2+100 and +250: the Weather Conditions dialog of the attacker, Start deployment at "
                 "(1920,1143); cb4: phase 3 Deployment at tick 136"),
            Step("start battle", (f"350:click:1920,147{CLIENT}", f"400:click:1920,147{CLIENT}"),
                 "cb4 frame_on2+240: Start Battle at (1920,148); the conflict at cb4 505.970 s"),
            Step("game menu", (f"550:click:22,20{CLIENT}",), "cb4 frame_on2+610: the Game Menu open"),
            Step("concede", (f"620:click:1920,853{CLIENT}",), "cb4 frame_on2+610: Concede Defeat at (1920,853)"),
            Step("confirm", (f"690:click:1882,1036{CLIENT}",),
                 "cb4 frame_on2+660: the quit dialog's tick at (1882,1038); 0x11211180 at cb4 539.913 s"),
            Step("end battle", (f"780:click:1920,1054{CLIENT}",),
                 "cb4 frame_on2+820 and +3000: the Crushing Defeat panel, End Battle at (1920,1054) (Save Replay "
                 "above it; frontend_pydna's End Battle position is below this panel)"),
            Step("dismiss the results", (f"1000:click:1920,2122{CLIENT}",),
                 "cb6_route frame_on2+820: End Battle leads to a loading screen with the battle's results (no button "
                 "taken), then the campaign map: frame_on2+900 to +2600, its Crushing Defeat panel at the bottom with "
                 "the tick at (1920,2122); the campaign is loaded again (cb6 probe hits: LoadingGame, WorldCreated and "
                 "FirstTickAfterWorldCreated 2 each) and BattleCompleted did not come in 520 s with the panel up"),
        ),
        markers=(
            Marker("campaign world", probe(0x106BA23E, 0x106BC09B)),
            Marker("first tick", probe(0x106C3A92)),
            Marker("attack order", probe(0x10985B48)),
            Marker("pending battle", probe(0x107897FB)),
            Marker("Attack taken", probe(0x110E9F04)),
            Marker("conflict", probe(0x1018583F)),
            Marker("quit dialog", probe(0x11211180)),
            Marker("campaign tick: BattleCompleted", probe(0x10753E83)),
        ),
        limit=1800, stall=600,
        screenshots="on1+40,on1+108,on1+345,on2+100,on2+240,on2+610,on2+660,on2+760,on2+820,on2+900,on2+1000,"
                    "on2+1100,on2+1200,on2+1300,on2+1450,on2+1650,on2+1900,on2+2200,on2+2600",
        phases=("7", "C", "D"), profile_from="t2_end_turn", stop_after="10753e83+90", last_frame=True),
    "campaign_save": Route(
        about="the Rome campaign started (campaign start-up mode, main_rome), the Game Menu's Save, the save panel's name "
              "box cleared and \"csave\" typed, the panel's OK: the game saves under that name in the run's profile",
        mode="campaign", mode_arg="main_rome", force_exit=False, ticks=None,
        steps=(
            Step("objective dialog", ("on:rom_politics_rome_council", f"200:click:1920,1298{CLIENT}"),
                 "the tick of the \"Objective Issued!\" dialog, frames counted from the game's line "
                 "rom_politics_rome_council (commit b17af8d: t1_end_turn frame 537)"),
            Step("event panel", ("280:key:ESCAPE",),
                 "ESC closes the \"You are Rome\" panel at the top left (cs2_save: up at frame_380, gone at frame_440 "
                 "after the ESC at frame 385); the Game Menu does not come up (cs2_save's Save click 80 frames later "
                 "found no menu: frame_470, frame_520)"),
            Step("game menu", ("400:key:ESCAPE",), "a second ESC brings up the Game Menu (cs3_save frame_560)"),
            Step("save", (f"480:click:1920,803{CLIENT}",),
                 "Save, the Game Menu's second button (cs1_esc frame_600; cs3_save frame_560): the Save Game panel, its "
                 "name box holding \"Rome 272 BC\" (cs3_save frame_620)"),
            Step("clear the name", tuple(f"{580 + 5 * k}:key:BACK" for k in range(40)),
                 "40 backspaces empty the name box, whose OK is then greyed (cs3_save frame_900)"),
            Step("type the name", tuple(f"{800 + 6 * k}:key:{c}" for k, c in enumerate("CSAVE")),
                 "the keys C, S, A, V, E: the box shows \"csave\" (cs3_save frame_950; without a shift state the game "
                 "makes lower-case letters)"),
            Step("ok", (f"860:click:1880,1165{CLIENT}",),
                 "the panel's OK, the tick left of its cross under the name box (cs3_save frame_950). RETURN in the box "
                 "saves too (cs3_save: csave.save written, SavingGame at 548.3 s) without passing the OK's branch of "
                 "0x111ce540 (111ce72d=0)"),
        ),
        markers=(
            Marker("first tick", probe(0x106C3A92)),
            Marker("save panel's OK", probe(0x111CE72D)),
            Marker("saving", probe(0x107E6DA0)),
        ),
        limit=1500, stall=600, screenshots="560,620,900,950,1000", stop_after="107e6da0+40", last_frame=True),
    "frontend_load": Route(
        about="the front end of a copy of the profile of the run labelled manual_save (route campaign_save), its "
              "Campaigns panel's Load Campaign, the save in its list and Load: the saved campaign loads and its first "
              "tick runs",
        mode="front_end", mode_arg=None, force_exit=False, ticks=None,
        steps=(
            Step("campaigns panel", ("on:TIME TO FIRST FRAME", f"250:move:35,917{CLIENT}", f"290:move:150,917{CLIENT}"),
                 "the eagle, first of the front end's round buttons at the left: hovering opens its Campaigns panel "
                 "(cs4_fe frame_300, frame_400); the mouse then goes into the panel"),
            Step("load campaign", (f"310:click:220,830{CLIENT}",),
                 "Load Campaign, the panel's first entry (cs4_fe frame_400): the Load Campaign screen, its list the "
                 "profile's saves (cs5_load frame_450: csave, turn 1)"),
            Step("the save", (f"450:click:1770,1271{CLIENT}",), "the list's first row (cs5_load frame_690)"),
            Step("load", (f"520:click:1722,1460{CLIENT}",), "the screen's Load, left of Delete under the list (cs5_load "
                                                             "frame_690)"),
        ),
        markers=(
            Marker("front end", probe(0x11056DBA)),
            Marker("load button", probe(0x1125F65E)),
            Marker("loading", probe(0x107E4301)),
            Marker("first tick", probe(0x106C3A92)),
        ),
        limit=1500, stall=600, screenshots="450,560,700", profile_from="manual_save", stop_after="106c3a92+20",
        last_frame=True),
}


def events_of(route: Route) -> str:
    """The route's steps as one live.exe --input argument."""
    return ";".join(e for step in route.steps for e in step.events)


def command(label: str, route: Route, limit: float | None = None, lock_wait: float | None = None,
            exclusive: bool = False) -> list[str]:
    """battle_ticks.py run's command line for the route."""
    cmd = [sys.executable, str(Path(battle_ticks.__file__)), "run", label, "--mode", route.mode, "--max-frames", "0",
           "--limit", str(int(limit or route.limit)), "--stall", str(int(route.stall))]
    if route.steps:
        cmd += ["--input", events_of(route)]
    if route.mode_arg is not None:
        cmd += ["--mode-arg", route.mode_arg]
    if not route.force_exit:
        cmd.append("--no-force-exit")
    if route.ticks is not None:
        cmd += ["--ticks", str(route.ticks)]
    if route.screenshots:
        cmd += ["--screenshots", route.screenshots]
    if route.profile_from is not None:
        cmd += ["--profile-from", route.profile_from]
    if route.stop_after is not None:
        cmd += ["--stop-after", route.stop_after]
    if route.last_frame:
        cmd.append("--last-frame")
    if lock_wait is not None:
        cmd += ["--lock-wait", str(int(lock_wait))]
    if exclusive:
        cmd.append("--exclusive")
    return cmd


def check(text: str, run: dict | None, route: Route) -> tuple[list[tuple[str, str | None]], list[str]]:
    """Each marker with the log line that shows it (None: not found after the marker before), and what else keeps the
    session from being whole (a STOP line, live.exe's exit code, a run record that is not this log's)."""
    found, at, problems = [], 0, []
    for marker in route.markers:
        hit = re.compile(marker.pattern, re.M).search(text, at)
        if hit is None:
            found.append((marker.name, None))
            continue
        start, end = text.rfind("\n", 0, hit.start()) + 1, text.find("\n", hit.start())
        end = len(text) if end == -1 else end
        found.append((marker.name, text[start:end].rstrip("\r")))
        at = end
    stop = re.search(gameplay_ladder.STOP + ".*", text)
    if stop:
        problems.append(f"STOP line: {stop.group(0).strip()}")
    for pattern in gameplay_ladder.CLOSES:
        close = re.search(pattern + ".*", text)
        if close:
            problems.append(f"a WM_CLOSE for the game's window: {close.group(0).strip()}")
    if run is None:
        problems.append("no summary.json beside the log that is its record (log_sha256): live.exe's exit code is not known")
        return found, problems
    if run.get("exit_code") != 0:
        problems.append(f"live.exe's exit code is {run.get('exit_code')}, not 0 ({run.get('verdict')})")
    seen = [p.get("value") for p in run.get("phases") or []]
    for value in route.phases:
        if value not in seen:
            problems.append(f"battle phase {value} is not in the run's tick logs (summary.json phases: {', '.join(map(str, seen)) or 'none'})")
    return found, problems


def read_run(path: Path) -> tuple[str, dict | None]:
    log = path / "run.txt" if path.is_dir() else path
    text = log.read_text(encoding="utf-8", errors="replace")
    digest = hashlib.sha256(log.read_bytes()).hexdigest()
    try:
        run = json.loads((log.parent / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        run = None
    return text, run if run is not None and run.get("log_sha256") == digest else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run")
    r.add_argument("label")
    r.add_argument("--route", default=next(iter(ROUTES), None), choices=sorted(ROUTES))
    r.add_argument("--limit", type=float, help="seconds: live.exe --max-seconds (default: the route's)")
    r.add_argument("--lock-wait", type=float, help="wait at most S s for this checkout's lock and a live-run slot (exit 3)")
    r.add_argument("--exclusive", action="store_true", help="the machine to the session alone (every live-run slot); "
                                                            "default: one shared slot")
    r.add_argument("--dry-run", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("run", type=Path)
    c.add_argument("--route", default=next(iter(ROUTES), None), choices=sorted(ROUTES))
    sub.add_parser("routes")
    args = ap.parse_args(argv)
    if args.what == "routes":
        for name, route in ROUTES.items():
            print(f"{name}: {route.about}")
            for step in route.steps:
                print(f"    {step.name}: {';'.join(step.events)}  ({step.source})")
            print("    markers: " + ", ".join(m.name for m in route.markers))
        return 0
    if args.route is None:
        ap.error("no route is defined")
    route = ROUTES[args.route]
    if args.what == "run":
        cmd = command(args.label, route, args.limit, args.lock_wait, args.exclusive)
        print(subprocess.list2cmdline(cmd))
        if args.dry_run:
            return 0
        code = subprocess.call(cmd, cwd=str(battle_ticks.ROOT))
        if code == 3:
            return 3
        return main(["check", str(battle_ticks.OUT / args.label), "--route", args.route])
    text, run = read_run(args.run)
    found, problems = check(text, run, route)
    for name, line in found:
        print(f"{name}: " + (line if line is not None else "NOT FOUND after the marker before"))
    for problem in problems:
        print(problem)
    whole = all(line is not None for _, line in found) and not problems
    print("session: whole" if whole else "session: not whole")
    return 0 if whole else 1


if __name__ == "__main__":
    raise SystemExit(main())
