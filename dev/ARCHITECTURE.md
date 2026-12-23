# How ClipDock is put together

Two packages. `core` knows about links, sites and files and never imports Qt. `gui` is the window. Everything slow runs in a thread of its own and reports back with Qt signals.

## A link's way through

1. `gui/composer.py` takes the text. `core/links.py` finds the links in it and guesses from the address alone what they are, so the window can react at once.
2. `core/engine.py` reads the page through yt-dlp and turns the answer into the plain classes of `core/models.py`. `core/formats.py` boils a site's dozens of streams down to one entry per resolution.
3. Pressing Download makes a request. `gui/downloads.py` holds the queue and one `core/history.py` record per download, so everything survives a restart.
4. The engine saves into a hidden work folder (`core/staging.py`) and moves the finished file out. A paused download continues from the pieces in that folder.
5. Anything that goes wrong ends in `core/errors.py`. Each known cause is one row with a code for the log, a sentence for the user and the action behind the card's button.

## When a site says no

`Engine._another_way` picks the next approach, from cheap to expensive:

| Step | What it does |
| --- | --- |
| `quick` | YouTube only: list the qualities without solving its JavaScript challenge |
| none | yt-dlp as it is |
| `sign_in` | with the user's cookies, only after the site asked and only if they set it up |
| `impersonate` | with a browser's network fingerprint (curl_cffi) |
| `page` | `core/pages.py` reads the page itself |

What worked is kept in `VideoInfo.via` and used again for the download, which has two steps of its own: asking for the file as a browser, and fetching the whole file when a site will not hand out part of it for a clip. If the last step fails too, the user sees the first reason, since that one is about the site.

`core/pages.py` looks at what a page declares about its media, then at embedded players, then at files its scripts mention. Threads, Reddit, Vimeo and Bloomberg have routes of their own in `ROUTES`. To add a site there, add a pattern and a method, and a link to `tests/sites.json`.

## yt-dlp

Only `core/ytdlp.py` imports it. ClipDock ships one version, pinned in `requirements.txt`, and can put a newer one in `%LOCALAPPDATA%\ClipDock\engine`. A new copy is checked against PyPI's SHA-256 and has to start in a separate process (`--engine-check`) before it is used. If it ever fails to load, the built-in one takes over.

Since any newer yt-dlp may be running, code that touches it uses its public classes, and optional extras are wrapped so that their absence costs a feature and not the program.

`core/network.py` changes two things about every connection: it skips addresses that do not answer, and it asks for `http://` addresses over `https://` first.

## Where things are kept

| What | Where |
| --- | --- |
| Settings, history, pictures | `%LOCALAPPDATA%\ClipDock` |
| Newer yt-dlp | `%LOCALAPPDATA%\ClipDock\engine` |
| FFmpeg, if ClipDock installed it | `%PROGRAMDATA%\ClipDock\runtime`, or `%LOCALAPPDATA%\ClipDock\runtime` if that cannot be written |
| Log | `%LOCALAPPDATA%\ClipDock\logs\app.log`, without links or titles |
| Unfinished downloads | `.clipdock-parts`, hidden, in the download folder |

## Tests

`tests/support.py` starts a small website and a yt-dlp extractor for it, so most tests run the real engine, the real yt-dlp and the real FFmpeg without the internet. `tests/gui_support.py` does the same for the window.

Whether real sites work is a different question with a different answer every week. `tools/check_sites.py` tries the links in `tests/sites.json`; add `--save` to download them as well and look inside the files. It is not part of CI, because many sites turn data centres away.

## Making a release

1. Update the pin in `requirements.txt`, then run `scripts\setup.ps1`, the tests and `tools\check_sites.py --report docs\SITES.md`.
2. Change the version in `youtube_downloader/__init__.py`, `scripts/clipdock.iss` and `scripts/installer/info-before.txt`; a test compares them. Add the changes to `dev/CHANGELOG.md`.
3. Run `scripts\build_installer.ps1`. It builds the program, starts it once to check it, packs it and prints the SHA-256.
4. Attach `dist\ClipDock-Setup.exe` to a GitHub release tagged `v` and the version. The update check in the app looks for exactly that file name.
