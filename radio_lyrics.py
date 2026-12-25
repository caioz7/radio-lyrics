#!/usr/bin/env python3
"""radio-lyrics — synced lyrics in the terminal for whatever is playing (radio, mpv, anything).

Two ways to know what's playing and where in the song it is:
  * Shazam: records the audio (whole system, or a single app with --app), identifies the
    song and the position inside it. Works with anything, including internet radio.
  * MPRIS: when --app matches a player that reports title, length and position over
    MPRIS (Spotify, Elisa, VLC…), those are used directly: exact sync, pause/seek aware.
Synced lyrics come from lrclib.net.

Usage: radio-lyrics [--app NAME] [--apps] [--offset SEC] [--interval SEC] [--device NAME]
Keys:  q quits · + / - shift lyrics by 0.5s
"""
import argparse, asyncio, json, os, re, shutil, signal, sys, tempfile, termios, time, tty
import textwrap, urllib.parse, urllib.request

from shazamio import Shazam

__version__ = "0.2.0"
# lrclib asks clients to identify themselves; replace with your repository URL
USER_AGENT = f"radio-lyrics/{__version__} (+https://github.com/SEU_USUARIO/radio-lyrics)"
SAMPLE_SECONDS = 10       # length of each recording sent for recognition
MPRIS_POLL_SECONDS = 1.0  # how often MPRIS players are queried
MPRIS_PREFIX = "org.mpris.MediaPlayer2."

# ---------------------------------------------------------------- i18n
def _is_portuguese():
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if value:
            return value.lower().startswith("pt")
    return False

PT = _is_portuguese()

MESSAGES = {  # key: (english, portuguese)
    "listening":       ("listening…", "ouvindo…"),
    "not_recognized":  ("listening… (couldn't recognize what's playing)",
                        "ouvindo… (não reconheci o que está tocando)"),
    "waiting_app":     ("waiting for '{}' to play something…", "esperando '{}' tocar alguma coisa…"),
    "searching":       ("searching lyrics…", "buscando letra…"),
    "not_found":       ("lyrics not found on lrclib", "letra não encontrada no lrclib"),
    "record_error":    ("audio capture failed", "erro ao gravar áudio"),
    "recognize_error": ("recognition error: {}", "erro no reconhecimento: {}"),
    "instrumental":    ("♫ instrumental ♫", "♫ instrumental ♫"),
    "unsynced":        ("(unsynced lyrics)", "(letra sem sincronia)"),
    "missing_tools":   ("radio-lyrics: missing required tools: {}", "radio-lyrics: faltando no sistema: {}"),
    "apps_audio":      ("Apps playing audio (use with --app):", "Programas tocando áudio (use com --app):"),
    "apps_mpris":      ("MPRIS players (exact sync when the track has a length):",
                        "Players MPRIS (sincronia exata quando a faixa tem duração):"),
    "apps_none":       ("  (none)", "  (nenhum)"),
}

def msg(key, *args):
    text = MESSAGES[key][1 if PT else 0]
    return text.format(*args) if args else text

# ---------------------------------------------------------------- helpers
async def run(*cmd):
    """Run a command, return (exit code, stdout). Missing binaries count as failures."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        return 127, ""
    out, _ = await proc.communicate()
    return proc.returncode, out.decode(errors="replace")

def name_matches(app, *names):
    app = app.lower()
    return any(app in (name or "").lower() for name in names)

# ---------------------------------------------------------------- lrclib
def _http_get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)

def _clean_title(title):
    """Strip things like '(1998 Remaster)', '[Official Video]' or ' - Live Version'."""
    cleaned = re.sub(r"\s*[\(\[].*?[\)\]]", "", title)
    cleaned = re.sub(r"\s+-\s+.*(remaster|version|vers[aã]o|live|ao vivo|edit|mix).*$", "",
                     cleaned, flags=re.I)
    return cleaned.strip() or title

def _clean_artist(artist):
    """Strip YouTube channel noise like 'VEVO' or ' - Topic'."""
    return re.sub(r"(VEVO|\s+-\s+Topic)$", "", artist).strip() or artist

def fetch_lyrics(title, artist, song_position, expected_duration=None):
    """Return {"kind": "synced"|"plain"|"instrumental", "lines": ..., "duration": ...} or None.

    With expected_duration (from MPRIS), only versions within a few seconds of that length
    are accepted, so the timestamps really match the recording being played.
    """
    artist = _clean_artist(artist)
    main_artist = re.split(r"\s+(feat\.?|ft\.?|&|x|e)\s+|,", artist, flags=re.I)[0].strip()
    pairs = [(t, a) for t in dict.fromkeys([title, _clean_title(title)])
                    for a in dict.fromkeys([artist, main_artist])]
    if " - " in title:  # video titles are often "Artist - Song (Official Video)"
        left, right = title.split(" - ", 1)
        pairs.append((_clean_title(right), left.strip()))
    queries = [{"track_name": t, "artist_name": a} for t, a in pairs]
    queries.append({"q": f"{_clean_title(title)} {main_artist}"})

    candidates = []
    for params in queries:
        try:
            candidates += _http_get_json("https://lrclib.net/api/search?" + urllib.parse.urlencode(params)) or []
        except Exception:
            continue
        if any(c.get("syncedLyrics") for c in candidates):
            break

    if expected_duration:
        plausible = [c for c in candidates if abs((c.get("duration") or 0) - expected_duration) <= 4]
        candidates = plausible  # strict: a different cut of the song would be out of sync
    else:
        # the right version must be at least as long as where the song currently is
        plausible = [c for c in candidates if (c.get("duration") or 0) + 5 >= song_position]
        candidates = plausible or candidates
    for c in candidates:
        if c.get("syncedLyrics"):
            return {"kind": "synced", "lines": parse_lrc(c["syncedLyrics"]), "duration": c.get("duration")}
    for c in candidates:
        if c.get("instrumental"):
            return {"kind": "instrumental", "duration": c.get("duration")}
        if c.get("plainLyrics"):
            return {"kind": "plain", "lines": c["plainLyrics"].splitlines(), "duration": c.get("duration")}
    return None

def parse_lrc(lrc):
    """Parse LRC text into a sorted list of (seconds, line)."""
    result = []
    for raw in lrc.splitlines():
        stamps = re.findall(r"\[(\d+):(\d+(?:\.\d+)?)\]", raw)
        text = re.sub(r"\[[^\]]*\]", "", raw).strip()
        for minutes, seconds in stamps:
            result.append((int(minutes) * 60 + float(seconds), text))
    return sorted(result)

# ---------------------------------------------------------------- state
class State:
    def __init__(self):
        self.title = self.artist = None
        self.lyrics = None
        self.anchor = None       # (monotonic time of the measurement, song position at that moment)
        self.paused = False
        self.source = None       # "shazam" or "mpris": who owns the current track
        self.status = msg("listening")
        self.offset = 0.0        # manual adjustment in seconds
        self.last_match = 0.0

    def position(self):
        """Current position inside the song, in seconds."""
        if not self.anchor:
            return None
        measured_at, song_pos = self.anchor
        elapsed = 0 if self.paused else time.monotonic() - measured_at
        return song_pos + elapsed + self.offset

    def duration(self):
        return (self.lyrics or {}).get("duration")

    def clear(self, status):
        self.title = self.artist = self.lyrics = self.anchor = None
        self.paused = False
        self.source = None
        self.status = status

    async def load_track(self, title, artist, anchor, source, expected_duration=None):
        """Switch to a new track and fetch its lyrics. Returns the lyrics (or None)."""
        self.title, self.artist, self.lyrics = title, artist, None
        self.anchor, self.source, self.paused = anchor, source, False
        self.status = msg("searching")
        try:
            lyrics = await asyncio.to_thread(fetch_lyrics, title, artist, anchor[1], expected_duration)
        except Exception:
            lyrics = None
        if self.source == source and (self.title, self.artist) == (title, artist):
            self.lyrics = lyrics
            self.status = "" if lyrics else msg("not_found")
        return lyrics

# ---------------------------------------------------------------- PipeWire: per-app audio
async def audio_streams():
    """Playback streams currently known to PipeWire (one per app, sometimes more)."""
    code, out = await run("pw-dump")
    if code != 0:
        return []
    streams = []
    for obj in json.loads(out or "[]"):
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        streams.append({
            "serial": props.get("object.serial"),
            "app": props.get("application.name") or props.get("node.name") or "?",
            "binary": props.get("application.process.binary") or "",
            "media": props.get("media.name") or "",
            "running": info.get("state") == "running",
        })
    return streams

async def find_stream(app):
    matches = [s for s in await audio_streams() if name_matches(app, s["app"], s["binary"])]
    matches.sort(key=lambda s: not s["running"])  # prefer the one actually playing
    return matches[0] if matches else None

# ---------------------------------------------------------------- MPRIS
async def mpris_players():
    code, out = await run("busctl", "--user", "--json=short", "call", "org.freedesktop.DBus",
                          "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames")
    if code != 0:
        return []
    return sorted(n for n in json.loads(out)["data"][0] if n.startswith(MPRIS_PREFIX))

async def mpris_snapshot(bus_name):
    """Title, artist, length, position and status of an MPRIS player (seconds)."""
    code, out = await run("busctl", "--user", "--json=short", "call", bus_name, "/org/mpris/MediaPlayer2",
                          "org.freedesktop.DBus.Properties", "GetAll", "s", "org.mpris.MediaPlayer2.Player")
    if code != 0:
        return None
    try:
        props = json.loads(out)["data"][0]
    except (ValueError, KeyError, IndexError):
        return None

    def value(mapping, key, default=None):
        return (mapping.get(key) or {}).get("data", default)

    meta = value(props, "Metadata", {}) or {}
    artists = value(meta, "xesam:artist", []) or []
    return {
        "title": value(meta, "xesam:title", "") or "",
        "artist": ", ".join(artists) if isinstance(artists, list) else str(artists),
        "length": (value(meta, "mpris:length", 0) or 0) / 1e6,
        "position": (value(props, "Position", 0) or 0) / 1e6,
        "status": value(props, "PlaybackStatus", "") or "",
    }

async def mpris_for_app(app):
    """Snapshot of the MPRIS player matching `app`, preferring one that is playing."""
    best = None
    for name in await mpris_players():
        if not name_matches(app, name[len(MPRIS_PREFIX):]):
            continue
        snap = await mpris_snapshot(name)
        if snap and (best is None or snap["status"] == "Playing"):
            best = snap
        if best and best["status"] == "Playing":
            break
    return best

async def mpris_loop(state, args):
    """Owns the track whenever the player gives usable metadata + position."""
    rejected = None   # track whose MPRIS data can't be used (no lyrics match, stuck position)
    previous = None   # (track, position) from the last poll
    stuck = 0
    while True:
        await asyncio.sleep(MPRIS_POLL_SECONDS)
        snap = await mpris_for_app(args.app)
        usable = (snap and snap["title"] and snap["length"] > 0
                  and snap["status"] in ("Playing", "Paused"))
        if not usable:
            if state.source == "mpris":
                state.clear(msg("listening"))  # hand over to Shazam
            previous, stuck = None, 0
            continue

        track = (snap["title"], snap["artist"])
        # some players report Position = 0 forever; don't trust those
        if snap["status"] == "Playing" and previous == (track, snap["position"]):
            stuck += 1
        else:
            stuck = 0
        previous = (track, snap["position"])
        if stuck >= 3:
            rejected = track
        if track == rejected:
            if state.source == "mpris":
                state.clear(msg("listening"))
            continue

        anchor = (time.monotonic(), snap["position"])
        if state.source != "mpris" or (state.title, state.artist) != track:
            lyrics = await state.load_track(*track, anchor, "mpris", expected_duration=snap["length"])
            if lyrics is None:
                rejected = track  # wrong/unknown recording: let Shazam identify it from the audio
                state.clear(msg("listening"))
                continue
        state.anchor = anchor
        state.paused = snap["status"] == "Paused"

# ---------------------------------------------------------------- Shazam: capture + recognition
async def default_monitor_source():
    _, out = await run("pactl", "get-default-sink")
    return out.strip() + ".monitor"

async def _stop(proc):
    if proc.returncode is None:
        proc.send_signal(signal.SIGINT)  # lets pw-record/ffmpeg finish the WAV header
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()

async def record_sample(args, path):
    """Record SAMPLE_SECONDS of audio. Returns (monotonic start time, None) or (None, error)."""
    if args.app:
        stream = await find_stream(args.app)
        if not stream:
            return None, msg("waiting_app", args.app)
        cmd = ["pw-record", "--target", str(stream["serial"]), "--rate", "16000", "--channels", "1",
               "--format", "s16", "-P", "{ node.dont-fallback = true }", path]
    else:
        source = args.device or await default_monitor_source()
        cmd = ["ffmpeg", "-loglevel", "quiet", "-y", "-f", "pulse", "-i", source,
               "-t", str(SAMPLE_SECONDS), "-ac", "1", "-ar", "16000", path]
    started_at = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    # pw-record has no duration option, so it is stopped after SAMPLE_SECONDS;
    # ffmpeg stops by itself (-t) and only gets a safety margin
    limit = SAMPLE_SECONDS if args.app else SAMPLE_SECONDS + 5
    try:
        await asyncio.wait_for(proc.wait(), limit)
    except asyncio.TimeoutError:
        pass
    finally:
        await _stop(proc)
    ok = os.path.exists(path) and os.path.getsize(path) > 1000
    if not args.app and proc.returncode != 0:
        ok = False
    return (started_at, None) if ok else (None, msg("record_error"))

async def recognizer(state, args):
    shazam = Shazam()
    sample_path = os.path.join(tempfile.mkdtemp(prefix="radio-lyrics-"), "sample.wav")
    while True:
        if state.source == "mpris":  # the player is telling us everything already
            await asyncio.sleep(1)
            continue
        if os.path.exists(sample_path):
            os.remove(sample_path)
        started_at, error = await record_sample(args, sample_path)
        if started_at is None:
            if state.source != "mpris":
                state.clear(error)
            await asyncio.sleep(2)
            continue
        try:
            result = await shazam.recognize(sample_path)
        except Exception as exc:
            if state.source != "mpris":
                state.status = msg("recognize_error", type(exc).__name__)
            await asyncio.sleep(5)
            continue
        if state.source == "mpris":  # MPRIS took over while we were listening
            continue

        track, matches = result.get("track"), result.get("matches") or []
        if not track or not matches:
            # DJ talking, jingle, ads… keep the current song until it should have ended
            duration, pos = state.duration(), state.position()
            song_over = duration and pos and pos > duration + 3
            stale = not duration and time.monotonic() - state.last_match > 90
            if state.title is None or song_over or stale:
                state.clear(msg("not_recognized"))
            continue  # try again right away

        title, artist = track.get("title", "?"), track.get("subtitle", "?")
        # Shazam's offset is the song position at the *start* of the sample
        anchor = (started_at, float(matches[0].get("offset", 0)))
        if (title, artist) != (state.title, state.artist):
            await state.load_track(title, artist, anchor, "shazam")
        else:
            state.anchor = anchor  # re-sync to correct drift
        state.last_match = time.monotonic()

        # wait until the next check, but wake up early if the song should be ending
        next_check = time.monotonic() + args.interval
        while time.monotonic() < next_check and state.source == "shazam":
            duration, pos = state.duration(), state.position()
            if duration and pos and pos > duration - SAMPLE_SECONDS / 2:
                break
            await asyncio.sleep(0.5)

# ---------------------------------------------------------------- rendering
DIM, BOLD, HIGHLIGHT, RESET = "\033[2m", "\033[1m", "\033[1;36m", "\033[0m"

def mmss(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"

def truncate(text, width):
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"

def render(state):
    width, height = shutil.get_terminal_size((66, 8))
    lines = []
    pos = state.position()

    if state.title:
        clock = ""
        if pos is not None:
            clock = f" {mmss(pos)}" + (f"/{mmss(state.duration())}" if state.duration() else "")
        adjust = f" ({state.offset:+.1f}s)" if state.offset else ""
        icon = "⏸" if state.paused else "♪"
        header = f"{icon} {state.title} — {state.artist}"
        lines.append(BOLD + truncate(header, width - len(clock + adjust)) + RESET + DIM + clock + adjust + RESET)

    body_height = height - len(lines)
    body = []
    lyrics = state.lyrics
    if state.status or not lyrics:
        body = [DIM + truncate(state.status or "…", width) + RESET]
    elif lyrics["kind"] == "instrumental":
        body = [DIM + msg("instrumental") + RESET]
    else:
        if lyrics["kind"] == "synced":
            texts = [text or "♪" for _, text in lyrics["lines"]]
            current = -1
            for i, (stamp, _) in enumerate(lyrics["lines"]):
                if pos is not None and stamp <= pos:
                    current = i
        else:  # unsynced: scroll proportionally to the song duration
            texts = lyrics["lines"]
            duration = state.duration() or 1
            progress = min(1, max(0, (pos or 0) / duration))
            current = int(progress * (len(texts) - 1)) if texts else -1

        rows = []  # (lyric line index, wrapped row text)
        for i, text in enumerate(texts):
            for part in textwrap.wrap(text, width) or [""]:
                rows.append((i, part))
        focus = next((k for k, (i, _) in enumerate(rows) if i == current), 0)
        first = max(0, min(focus - body_height // 3, len(rows) - body_height))
        for i, text in rows[first: first + body_height]:
            if lyrics["kind"] == "synced" and i == current:
                body.append(HIGHLIGHT + text + RESET)
            elif lyrics["kind"] == "synced" and i < current:
                body.append(DIM + text + RESET)
            else:
                body.append(text)
        if lyrics["kind"] == "plain" and body_height > 1:
            body = body[: body_height - 1] + [DIM + msg("unsynced") + RESET]

    lines += body[:body_height]
    lines += [""] * (height - len(lines))
    return "\033[H" + "\n".join("\033[2K" + line for line in lines[:height])

async def draw_loop(state):
    previous = None
    while True:
        screen = render(state)
        if screen != previous:
            sys.stdout.write(screen)
            sys.stdout.flush()
            previous = screen
        await asyncio.sleep(0.1)

async def keyboard_loop(state):
    loop = asyncio.get_running_loop()
    keys = asyncio.Queue()
    fd = sys.stdin.fileno()
    loop.add_reader(fd, lambda: keys.put_nowait(os.read(fd, 32)))
    while True:
        for key in (await keys.get()).decode(errors="ignore"):
            if key in "qQ\x03":
                raise asyncio.CancelledError
            if key in "+=":
                state.offset += 0.5
            if key in "-_":
                state.offset -= 0.5

async def main(args):
    asyncio.get_running_loop().set_exception_handler(lambda *_: None)  # silence aiohttp noise
    state = State()
    state.offset = args.offset
    tasks = [asyncio.create_task(recognizer(state, args)), asyncio.create_task(draw_loop(state))]
    if args.app:
        tasks.append(asyncio.create_task(mpris_loop(state, args)))
    if sys.stdin.isatty():
        tasks.append(asyncio.create_task(keyboard_loop(state)))
    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()

# ---------------------------------------------------------------- entry point
async def list_apps():
    dim, reset = (DIM, RESET) if sys.stdout.isatty() else ("", "")
    print(msg("apps_audio"))
    streams = await audio_streams()
    for s in streams:
        binary = f" ({s['binary']})" if s["binary"] and s["binary"] != s["app"] else ""
        state = "▶" if s["running"] else "·"
        print(f"  {state} {s['app']}{binary}  {dim}{s['media']}{reset}")
    if not streams:
        print(msg("apps_none"))
    print()
    print(msg("apps_mpris"))
    players = await mpris_players()
    for name in players:
        snap = await mpris_snapshot(name) or {}
        song = " — ".join(x for x in (snap.get("title"), snap.get("artist")) if x)
        length = f" [{mmss(snap['length'])}]" if snap.get("length") else ""
        print(f"  {name[len(MPRIS_PREFIX):]}  {dim}{snap.get('status', '')} {song}{length}{reset}")
    if not players:
        print(msg("apps_none"))

def check_dependencies(args):
    needed = ["pw-dump", "pw-record"] if args.app or args.apps else ["ffmpeg", "pactl"]
    missing = [tool for tool in needed if not shutil.which(tool)]
    if missing:
        sys.exit(msg("missing_tools", ", ".join(missing)))

def cli():
    parser = argparse.ArgumentParser(prog="radio-lyrics",
                                     description="Synced lyrics in the terminal for whatever is playing.")
    parser.add_argument("--app", help="listen only to this app (e.g. mpv, spotify, firefox); "
                                      "uses its MPRIS data when available for exact sync")
    parser.add_argument("--apps", action="store_true", help="list apps playing audio and MPRIS players, then exit")
    parser.add_argument("--offset", type=float, default=0.0,
                        help="shift lyrics earlier (+) or later (-), in seconds")
    parser.add_argument("--interval", type=float, default=30.0,
                        help="seconds between song re-checks (default: 30)")
    parser.add_argument("--device", help="PulseAudio source to listen to when --app is not used "
                                         "(default: monitor of the default output)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args()
    check_dependencies(args)
    if args.apps:
        asyncio.run(list_apps())
        return

    fd = sys.stdin.fileno()
    saved_tty = termios.tcgetattr(fd) if sys.stdin.isatty() else None
    sys.stdout.write("\033[?1049h\033[?25l\033[2J")  # alternate screen, hide cursor
    sys.stdout.flush()
    try:
        if saved_tty:
            tty.setcbreak(fd)
        asyncio.run(main(args))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        if saved_tty:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved_tty)
        sys.stdout.write("\033[?25h\033[?1049l")  # restore cursor and screen
        sys.stdout.flush()
        sys.stderr = open(os.devnull, "w")  # hide aiohttp "unclosed session" warnings on exit


if __name__ == "__main__":
    cli()
