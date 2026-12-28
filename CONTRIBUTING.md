# Working on Kirinuki

## Setting up

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
    ./run.sh

`KIRINUKI_DATA=some/folder` keeps an experiment away from your own library.

## Tests

    ls tests/test_*.py | xargs -P 4 -n 1 ./python.sh -m pytest -q

About two and a half minutes. They make their own videos and need no graphics card. If you change how a picture is read, embedded or searched, also run [bench/score.py](bench/score.py) and say in the pull request what it printed before and after.

## Where things are

| Part | Files in `kirinuki/` |
|---|---|
| Reading video | `media.py`, `gops.py` (reads only the frames that matter, on the processor), `av1.py`, `shots.py`, `photos.py` |
| Hardware | `hw.py` tries every decoder and encoder and uses only those that reproduce a reference picture |
| Networks | `models.py`, `nets.py`, `weights.py` (fetches and checks them), `quant.py` (512 bytes per picture) |
| Finding | `search.py`, `text.py` (subtitles, speech), `signs.py` (text on screen), `faces.py`, `people.py` |
| Clips | `clips.py`, `exports.py`, `play.py`, `bins.py`, `review.py` |
| Editing programs | `editors.py`, `panel.py`, `timeline.py`, and the folders `premiere/` and `resolve/` |
| Files | `files.py`, `library.py`, `watch.py`, `uploads.py`, `storage.py`, `sync.py`, `bucket.py`, `care.py` |
| Work | `jobs.py`, `worker.py`, `machines.py`. The web server never touches the graphics card; a worker does, and leaves when it is done |
| People and running it | `auth.py`, `accounts.py`, `admin.py`, `local.py` (as a program), `ops.py`, `news.py`, `db.py` |
| Other ways in | `cli.py`, `tools.py` and `remote.py` (AI assistants) |

The page is in `web/`: React and TypeScript, no component library. Everything is square on purpose.

## Rules that are easy to miss

- Nobody may reach what belongs to another account. Every new route needs a test that tries.
- A person's file is never replaced or deleted before its successor has been checked.
- Steps in `db.py` are never edited once released. Add a new one.
- A new network needs a licence that lets anybody use it, and measurements that show it is worth its size.
- Text is written for people who edit video, not for people who write programs.

## Making a release

1. Change `VERSION` in `kirinuki/config.py`.
2. Push a tag such as `v3.0.0`. GitHub builds the packages for every system, starts each one on a clean machine, uploads and searches a video with it, and puts them in a draft release.
3. Read the draft and publish it.

To build one by hand: `python packaging/build.py linux-x64`. Any system can build any package, except the disk image for macOS, which needs a Mac. The networks are in the release `models-1`; when they change, make the next one and update `weights.json` with `python bench/export.py list`.
