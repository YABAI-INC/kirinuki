# Kirinuki from the command line

Everything the window does, for scripts and for people who prefer to type. The command is `kirinuki` on Linux, `kirinuki-cli.exe` in the program's folder on Windows, `Kirinuki.app/Contents/MacOS/kirinuki-cli` on a Mac, and `./python.sh -m kirinuki` from the source.

    kirinuki add ~/Footage --people auto --wait
    kirinuki search "a red car at night" --limit 5
    41@357.2-361.9  100%  5:57.2  Day 3 A-cam

A clip is written as `VIDEO@START-END`, in seconds. Every command that prints clips can feed one that takes them, with `-`:

    kirinuki search "waves on a beach" --per-video 2 | kirinuki export - --to selects --format prores
    kirinuki search --dialogue "the ice is thin" | kirinuki timeline - --to resolve

| Command | What it does |
|---|---|
| `search` | By words, `--picture`, `--like` a moment, `--person`, `--dialogue` or `--screen` for text in the picture |
| `list`, `stats` | What is in the library |
| `add`, `upload` | Index folders where they are, or send files to a server |
| `folders`, `scan`, `relink` | Watched folders, looking for changes, and telling it where a folder went |
| `queue`, `wait` | What it is working on and about how long it will take; pause, resume, retry; wait until it is done |
| `export`, `timeline`, `place` | Save clips, make a timeline file, or put clips in the open Premiere Pro or Resolve |
| `frame`, `text`, `tag` | One picture, the subtitles or speech of a video, tags |
| `verify`, `pack`, `unpack` | Check the files, and take the index data to another computer |
| `login`, `logout` | Use a Kirinuki elsewhere from now on |
| `shell` | Type one command after the other |
| `quit` | Close the one on this computer |
| `update` | Install the newest version while the app is closed. `--check` only says whether there is one |

`--help` after a command lists all its options, `--json` makes it print data for programs, and `--server` uses another Kirinuki once.

If Kirinuki is not running, a command starts it without a window. It closes by itself 15 minutes after its last use.

Exit codes: 0 done, 1 something went wrong, 2 the command was not understood, 3 nothing was found, 4 Kirinuki cannot be reached.

To let a script in without a password, set `KIRINUKI_SERVER` and `KIRINUKI_KEY`, with a key from **Settings, Apps**. Such a key can search and export but not delete.
