# ClipDock: the whole project on one page

Start here if you are new to this project, as a person or as an AI assistant. It says what ClipDock is, where it stands, how to work on it and what has been decided. How the code works is in [dev/ARCHITECTURE.md](dev/ARCHITECTURE.md).

## What it is

A free Windows app: paste a link, get the file. It saves videos, music, photos, subtitles and playlists from many sites, and it is made for everyday users, not for technical people. Abdallah Ahmed owns it, decides about it and is its only maintainer.

| | |
| --- | --- |
| Website | <https://getclipdock.github.io/> |
| Code and releases | <https://github.com/Abdalllah10Ahmed/ClipDock>, MIT licence |
| Runs on | Windows 10 and 11, 64-bit |
| Written in | Python 3.14, about 13,000 lines and 5,000 lines of tests. 3.11 to 3.13 should work as well, but only 3.14 is tested |
| Window | PySide6 (Qt 6), drawn with its own themes |
| Reading sites | yt-dlp, helped by curl_cffi (looks like a browser) and QuickJS (YouTube's challenge) |
| Joining and converting | FFmpeg, fetched on the first start if the computer has none |
| Packed with | PyInstaller and Inno Setup |

## Where it stands

*Written on 27 December 2026. Change this part whenever it stops being true.*

- **The latest release is 0.6.0,** published on 24 December 2026. It is a rewrite of the window and the engine; [dev/CHANGELOG.md](dev/CHANGELOG.md) lists what is in it. The release before it was 0.5.3.
- **`main` is what was released,** plus the count of downloads, the forms on GitHub, and a link to the website in Settings and in the installer, which people get with the next release. Nothing is half done, so the next version starts from here.
- **The website is online** since 27 December 2026, see "The website".
- **What to do next is open.** The ideas are under "What has been decided". The next thing to need attention is probably a site that changed, see "Known limits".

Checked for 0.6.0: all tests, on the owner's PC, in a fresh copy of the project and on GitHub; updating from 0.5.3 while the old version was open; a real download with the finished program; and 136 links to real sites, of which 134 worked ([docs/SITES.md](docs/SITES.md)).

Not checked: the blur of the Glass theme on a real screen, the browser button in Edge and Firefox, and a real Windows 10 computer.

### What people with an older version see

| Version | What happens |
| --- | --- |
| 0.5.1 to 0.5.3 | A notice at the start; one click installs the new version |
| 0.4.0 to 0.5.0 | A notice at the start. The built-in download fails, because it does not know the address GitHub uses today, so they have to get the installer from the release page |
| 0.3.0 | A notice at the start that leads to the release page |
| 0.2.0 | Only when they choose "Check for updates" |
| 0.1.0 | Nothing, it has no update check |

## Where things are

| Folder or file | What is in it |
| --- | --- |
| `youtube_downloader/core` | Links, sites, downloads, files. Never imports Qt |
| `youtube_downloader/gui` | The window |
| `tests` | The tests, a small website they run against, and `sites.json` with real links |
| `tools` | Try real sites, fetch FFmpeg and QuickJS, draw the icon, count the downloads |
| `scripts` | Set up, run, build, and the installer |
| `browser` | The page and the extension for the browser button |
| `docs` | Pictures for the README, and the list of sites that work |
| `dev` | How it works, what changed, licences of the parts it uses |
| `assets` | The icon |
| `.github/workflows` | What GitHub does by itself: the tests after every push (`ci.yml`), and the count of downloads a few times an hour (`downloads.yml`) |
| `.github/ISSUE_TEMPLATE` | The forms people fill in on GitHub: a link that does not work, another problem, an idea |
| `app.py` | Starts the program |

These are on the owner's PC and not in Git: `.venv` (Python packages), `vendor` (FFmpeg and QuickJS), `dist` (the finished program), `website` (the website, with a Git of its own), `promo` (the film, pictures and texts for sharing) and `build` (scratch, can be deleted at any time).

On GitHub there are two more branches, and both are best left alone. `website` forwards the first address of the website, `abdalllah10ahmed.github.io/ClipDock`, to the new one. `badges` holds one picture, the number of downloads in the README, and `downloads.yml` makes it. The badge of shields.io did this before, but it said "invalid" whenever GitHub turned shields.io down. After 60 days without any change to the project GitHub pauses the count, and the number stands still; "Enable workflow" on the Actions page starts it again.

## Work on it

In PowerShell, in the project folder:

```powershell
.\scripts\setup.ps1                                            # once: packages, FFmpeg, QuickJS
.\scripts\run.ps1                                              # start it from the source
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .   # all tests, about 3 minutes, no internet
.\.venv\Scripts\python.exe tools\check_sites.py                # real sites, needs the internet
.\scripts\build_installer.ps1                                  # dist\ClipDock-Setup.exe, needs Inno Setup 6.7 or newer
```

Running it from the source uses the same settings and list of downloads as the installed ClipDock. To keep them apart, set `LOCALAPPDATA` to another folder first. The tests do that by themselves.

A test may only use files that are in Git, and may not expect a generated video to have an exact size: every computer encodes it a little differently. Before pushing, run them in a fresh clone with `vendor` copied in. The pictures `assets\app-*.png`, for example, are made by a build and are missing there. It may not count on being quick either: GitHub's computers are slower, and what passes here by luck fails there now and then.

## The website

<https://getclipdock.github.io/> is one page of plain HTML, CSS and JavaScript, with nothing to build. One moving light lies behind all of it, and it wears the colours of the look somebody picks. It has a repository of its own, [getclipdock/getclipdock.github.io](https://github.com/getclipdock/getclipdock.github.io), because GitHub gives that address, for free, only to an organization called `getclipdock`. The owner made one for it. On his PC the page is in `website`. What is pushed to its `main` is online about a minute later.

The version and the size of the installer come from the latest release by themselves. The rest needs a hand when it changes in the app:

| When this changes | Change this on the website |
| --- | --- |
| The list of sites in `docs/SITES.md` | The names and the date in `index.html`; what does not work, in `app.js` |
| The colours in `gui/themes.py` | `looks.css`, the list of looks in `window.js`, and the colours of the light in `sky.js` |
| The window | Its model, in `index.html`, `window.css` and `window.js` |
| What people have to know before they install it | "Before you install" and "Questions" in `index.html` |

It has no cookies, no trackers and nothing from other companies, and it stays that way.

## What has been decided

**How it should feel**

- For everyday users: short, plain words, no jargon, one clear thing to do. Calm rather than heavy.
- It must not look like a template or a quick AI job. No loud colours next to each other, no coloured boxes around what the mouse touches, no decoration without a purpose.
- One accent colour per theme, the distances in `gui/style.py` and no others, icons from Lucide.
- Every theme has a character of its own. Two that look alike are one too many.
- Nothing is done behind the user's back: no adverts, no tracking, nothing ticked in advance in the installer, and a large download is offered, not started.
- An error says what happened and offers what helps. Sizes and progress are shown wherever they can be known, and a paused download goes on from the same byte.

**What stays, what goes**

- All seven modes stay: Video, Audio, Photos, Thumbnail, Subtitles, Playlist, Batch.
- No logins and no cookies files. There was a setting for it during 0.6.0, and the owner had it removed. Do not bring it back.
- No getting around copy protection (DRM), paywalls or private accounts.
- Not in the browser stores. The button is a bookmark, or an extension people load themselves.
- Perhaps later: skipping sponsor parts (SponsorBlock) and following channels.
- The name stays ClipDock for now. Other apps use it too, so the website says that this one has nothing to do with them.

**What must not change, or older versions lose their way**

- The release tag is `v` and the version, and its file is called exactly `ClipDock-Setup.exe`.
- `ProductAppId` in `scripts/clipdock.iss`. Windows recognises an installed ClipDock by it.
- Settings and downloads of older versions still have to open. `core/history.py` converts them.

**How changes are made**

- Nothing is pushed, released or changed on GitHub without the owner's yes.
- Commits carry the owner's name only: no "Co-Authored-By" lines and no mention of AI tools, because GitHub lists those as contributors. On the owner's PC, `.git/hooks/commit-msg` takes such lines out.
- Commit messages are one plain sentence about what is different now.
- New behaviour comes with a test, and the documents change together with the code.
- No new packages without a good reason. There are two in `requirements.txt`, and both are pinned.

## Known limits

- Private, members-only and 18+ posts do not open, and neither do sites that test for a real browser.
- Photos are as large as the site hands out. Instagram makes them smaller when they are uploaded.
- Some sites cannot continue a download. ClipDock says so and starts again.
- The installer is not signed, because a certificate costs money every year, so Windows warns about it.
- When a site stops working, it is usually yt-dlp that needs an update. ClipDock can fetch one without a new release.
