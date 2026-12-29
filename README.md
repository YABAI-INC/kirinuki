# Kirinuki

Find the shot you are thinking of in your own footage, and cut it into your edit. Describe what is on screen, search what is said or written, or look for a person. Free, open source, and it runs on your computer: nothing is uploaded.

- **Install it** as a program on Windows, macOS or Linux, or carry it on a drive.
- **Or host it** on a PC or server and give people a code to connect.

It does not need a graphics card. On six processor cores, an hour of video can be searched after about 45 seconds and is fully indexed in under two minutes. A graphics card allows a larger, more accurate network. [How that was measured](docs/BENCHMARKS.md).

## Get it

> **Not ready to install yet.** The first release is still being prepared. Until it is out there is nothing to download below, and a copy built from the source cannot fetch the networks it searches with. The code is here to read and to follow.

Download from [Releases](https://github.com/YABAI-INC/kirinuki/releases). Python and ffmpeg are included.

| System | File | Then |
|---|---|---|
| Windows 10 and 11 | `Kirinuki-…-setup.exe` | Run it. Windows may warn because the file is not signed: choose **More info**, **Run anyway**. No administrator needed |
| Windows, portable | `Kirinuki-…-win.zip` | Extract it, make an empty file called `portable` in its `app` folder to keep everything together, and open `Kirinuki.exe` |
| macOS 14 and later, Apple silicon | `Kirinuki-…-mac.dmg` | Drag it to Applications. The first time, allow it under **System Settings, Privacy & Security** |
| Linux, x86-64 or ARM | `Kirinuki-…-linux-….tar.gz` | Extract it and run `./install.sh`, or start `./kirinuki` where it is |

The first time, it fetches the network it searches with: 0.5 GB, or 1.6 GB if your graphics card can run the larger one. Faces, on-screen text and speech fetch theirs when you first turn them on. After that it works offline. Later versions install from inside the app, under **Admin, Server, Updates**.

Add a folder, wait for the first results, and search. Your files stay where they are and are not changed.

## What it does

**Search**
- Describe a shot in your own words, use a picture, or find more like one you have
- Subtitles, speech (transcribed on your computer) and on-screen text, in many languages
- People: it groups faces, real or drawn, and you name them. It merges groups that are clearly one person, asks about those that might be, one by one or all at once, and every merge can be undone. You can drag people together, into your own order and into folders. Then search for one person, or two together
- Photos as well as video
- Leave things out, set lengths, search inside results, filter by folder, tag or person

**Use what you find**
- Send clips to the timeline in Premiere Pro and DaVinci Resolve, or open a timeline in Final Cut Pro, Avid Media Composer and others. [Which versions, and what has been tried](docs/EDITORS.md)
- Collect clips in bins, trim and order them, and share a bin by link so that others can watch, comment, approve or reject without an account
- Export as MP4, ProRes, DNxHR, GIF, MP3 and more, with your own naming

**Keep a library**
- Folders are watched for new files, and moved files are recognised
- Network folders, NAS, and cloud storage, shown in place or kept in sync. [How](docs/STORAGE.md)
- Statistics, a check for missing and damaged files, and an index you can export and take to another computer

**Work with others**
- Accounts, invitations, limits, and more machines that share the work. [Hosting](docs/HOSTING.md)

**Automate**
- A [command line](docs/CLI.md) that does everything the window does
- Tools for AI assistants that support MCP. They can search, look at frames, read your timeline and place clips

## From the source

Needs Python 3.12, Node 20 or later, and ffmpeg.

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    ./run.sh            # builds the page, then http://localhost:8765

The first account you make there becomes the admin. `./install-service.sh` keeps it running and starts it with the computer. To run the larger network on a graphics card under Linux, install `requirements-nvidia.txt` instead, or see [docs/AMD.md](docs/AMD.md). On Windows any card with DirectX 12 works without extra steps.

[CONTRIBUTING.md](CONTRIBUTING.md) explains the code, the tests and how releases are made.

## Licence

[AGPL-3.0](LICENSE). You may use, change and share it, also at work. If you give others access to a changed version, over a network too, give them its source. The networks and programs it uses have licences of their own, listed in [THIRD-PARTY.md](THIRD-PARTY.md).
