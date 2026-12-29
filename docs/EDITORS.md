# Kirinuki and your editing application

Choose your program under **Settings, Editor**. After that, **Send to** on a result, a selection or a bin puts the clips there.

| Program | How clips arrive | Tried in the program itself |
|---|---|---|
| Premiere Pro 2018 and later | On your timeline, through a panel you can also search in | Yes, 27.0 on Windows |
| DaVinci Resolve Studio 18 and later, free edition up to 21.0 | On your timeline, through a script | No. Tested against an imitation that follows Resolve's documentation |
| DaVinci Resolve, free edition from 21.1 | Timeline file: `.xml` or `.otio` | No. The files were read back correctly by OpenTimelineIO |
| Final Cut Pro | Timeline file: `.fcpxml`, opened for you if Kirinuki runs on the same Mac | No. The file is valid by Apple's own definition of FCPXML 1.9 |
| Avid Media Composer | Timeline file: `.aaf`, with `.ale` and `.edl` | No. The files were read back correctly by OpenTimelineIO |
| Others | `.otio`, `.xml`, `.fcpxml`, `.edl` and `.csv` | No |

If you use one of the untried ones, please report how it went.

You can also let an AI assistant choose. For example:

> Look at my timeline. I need three shots of someone alone in snow for the gap at 0:42, nothing from the first episode.

## Premiere Pro

If Kirinuki runs as a program on the same computer, open **Settings, Editor** and press **Install**. Otherwise:

1. Open **Settings, Editor** and download the zip file. Extract it.
2. Run **Install on Windows** or **Install on Mac**. Windows may warn about a file from the internet: choose More info, then Run anyway.
3. Restart Premiere and open **Window > Extensions > Kirinuki**.
4. Press **Connect**. Your browser shows the same code; confirm it.

The panel is not signed by Adobe's store, so the installer turns on Premiere's setting for such panels (`PlayerDebugMode`) for your account. Other unsigned panels can then load too. The uninstaller in the same zip file removes the panel and can turn the setting off.

On the computer Kirinuki runs on, `./install-premiere.sh NAME` does all of this at once, already linked.

### Which versions

Premiere Pro 2018 (12.0) and later. The panel looks for each command before using it, so older versions differ only here:

| Version | Difference |
|---|---|
| Before 14.0.2 (early 2020) | Premiere cannot make a sequence by itself. Open one before placing clips |
| 2018, 2019 and possibly early 2020 | Premiere places a clip by its video track only, so a free pair such as V2 and A2 is needed, and the panel checks where the sound went |
| 2018 | The panel brings the certificates of Let's Encrypt, which this version does not know |

Premiere 2017 and earlier have a browser engine and commands too old for the panel.

## DaVinci Resolve

The script needs Python 3 on the computer Resolve runs on. Install it the same way as the panel: with the **Install** button, or from the zip file. Then open **Workspace > Scripts > Kirinuki** in Resolve and press **Connect**. Leave its small window open while you work.

- Clips are imported into a bin called Kirinuki and placed on the lowest free pair of tracks. If none is free, a pair is added. Resolve does not let scripts push clips along or overwrite them, so those two choices are missing.
- The free edition stopped running Python scripts in version 21.1. There, Send to Resolve makes a timeline file: open a project, then **File > Import > Timeline**, and choose the `.xml` file.

## Timeline files

For every program, also without a panel. Kirinuki cuts the clips in a format the program opens, with spare seconds on both sides, and writes a timeline that puts them in your order.

- If Kirinuki runs on your own computer, the files are saved in `Videos/Kirinuki`, and you can choose to use the original videos instead of new clips. Media Composer needs a plug-in to open some originals, such as MKV.
- Otherwise you get one zip file. Extract all of it before importing.

| Program | Import with | Usual clips |
|---|---|---|
| Premiere Pro | File > Import, the `.xml` file | H.264 |
| DaVinci Resolve | File > Import > Timeline, the `.xml` file | H.264 |
| Final Cut Pro | File > Import > XML, the `.fcpxml` file | ProRes |
| Media Composer | Link the clips in the Source Browser, then drag the `.aaf` file into a bin | DNxHR |

If clips are offline, relink them to the extracted folder. Notes from your bins come along where the format has room for them.

## Connect an AI assistant

Any assistant that supports remote MCP servers over HTTP works. Under **Settings, Apps**, make a key, and give the assistant the address and header it shows. Some assistants take a command instead, for example:

    claude mcp add --scope user --transport http kirinuki ADDRESS --header "Authorization: Bearer KEY"

Inside this project's folder, `.mcp.json` offers the same tools after `./python.sh -m kirinuki connect NAME`.

## What an assistant can do

| Tool | Result |
|---|---|
| `library` | Collections, what is searchable yet, video ids |
| `find` | Up to 6 searches at once, by picture or dialogue, on one labelled contact sheet |
| `look` | A row of frames per clip, to check movement and choose in and out points |
| `dialogue` | What is said in and around a clip |
| `editor_status`, `editor_timeline`, `editor_frame` | Your sequence, playhead, selection, gaps, and the picture at the playhead |
| `editor_place` | Cuts picks and puts them at the playhead, a time, the end, or only in the Kirinuki bin |
| `editor_mark` | Markers, and moving the playhead |
| `bins`, `save_to_bin` | Read and fill the bins you see in the app |
| `make_files` | The cut files, and a timeline for any of the programs above. Works without a panel or script |

## How your project stays safe

- Clips go on the lowest empty track. Nothing existing moves or is replaced unless the assistant is told to insert or overwrite.
- Everything is an ordinary edit, so Ctrl+Z undoes it.
- Clear the checkbox in the panel (under **Activity**) or in the script's window, and assistants and the web page can only look.
- The panel and the script know five commands and cannot run other code. A command that is not collected in time is dropped, not run later.
- The keys can search, look and cut clips for one user. They cannot delete videos, compress, upload, or manage accounts or folders. Disconnect one under Settings, or change your password to cancel them all.

## The files

Premiere does not open AV1 and is unreliable with MKV, so picks are cut to H.264 MP4 at full size, with a keyframe twice a second for smooth scrubbing and one spare second either side for trimming. Ask for ProRes or DNxHR when you plan to grade 10-bit footage; those files are large. They are saved in `Videos\Kirinuki` (`Movies/Kirinuki` on a Mac). If Kirinuki runs on another computer, the panel downloads them there. They stay until you delete them, because your project uses them.

## More about the Premiere panel

Linking, searching in the panel, fetching files and every command have been run inside Premiere Pro 27.0 (2027) on Windows 11: placing into an empty project, on a free track, insert, overwrite, the bin, markers, and the picture at the playhead. Older versions could not be run, because Adobe offers only recent ones. For those, the panel was run in the same browser and Node versions (`tests/old_engines.js`: Chromium 61, 74 and 88, for Premiere 2019 to 2024, and Chromium 56, just older than the 57 in Premiere 2018, where everything but the grid layout worked), with an imitation of Premiere that lacks the newer commands. If you use one, try placing a clip in a copy of a project first.

The automated tests use an imitation of Premiere's objects, so repeat a real run after a major Premiere update. The Mac installer has not been tried.

The panel uses Adobe's older panel system (CEP), which Premiere 27.0 still includes (12.0.1). CEP is reported to be [off by default from December 2028](https://hyperbrew.co/blog/uxp-plugins-in-premiere-2026/), so the panel will need moving to the newer system (UXP) before then.

Clips are written at an exact constant frame rate. Sources often have an uneven or rounded frame time, which Premiere would otherwise read as 23.77 or 23.81 fps.
