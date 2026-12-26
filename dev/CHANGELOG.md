# Changelog

The version number lives in `youtube_downloader/__init__.py`. Releases and their installers are on [GitHub](https://github.com/Abdalllah10Ahmed/ClipDock/releases).

## [Unreleased]

### New

- **A link to the website,** <https://getclipdock.github.io/>, in Settings and in the installer.

## [0.6.0] - 2026-12-24

A new window, a new engine underneath it, and a lot less code. History and settings from 0.5 are kept. The old list stays beside the new one as `history.0.5.json`, since 0.5 cannot read the new one.

### New

- **Paste, and it reads itself.** There is no Fetch button any more. ClipDock works out whether a link is a video, a song, photos, a playlist or a channel, and shows a card with its thumbnail, its title and one quality picker. Every mode is still there for when you want something else from it.
- **Photos.** Posts and albums from Instagram, Facebook, X, TikTok, Threads, Reddit, Pinterest, Flickr and others, the pictures of any web page, and links straight to a picture. ClipDock looks for the largest version the site has, shows how large it is, and saves it untouched, or as JPG or PNG, or made smaller. An album can be ticked photo by photo.
- **Several downloads at once,** one to six. Each has its own pause, continue, retry and cancel, and all of them survive a restart.
- **Pause and continue without losing anything.** A download goes on from the same byte, also after a restart, and its card says how far it is: "Paused, 43%, 120 MB of 280 MB".
- **Sizes before you download,** for sites that do not state them as well, and for every video of a playlist with a total for the ticked ones.
- **Save only a part,** such as 1:20 to 2:45, cut to the frame. Only that part is fetched, and the graphics card does the encoding where it can.
- **The download engine updates without a new ClipDock.** Newer versions of yt-dlp are fetched from PyPI, checked, tried out in a separate process and only then used. ClipDock tells you when there is one, or takes it by itself if you turn that on.
- **Many more sites.** Requests can look like a browser's (curl_cffi), YouTube's challenge is solved locally (QuickJS), and when yt-dlp has no answer ClipDock reads the page itself. Threads, Reddit, Vimeo, Bloomberg, Reuters, IGN, NPR, NHL, Formula 1, Substack and others work that way now. `docs/SITES.md` has the tested list.
- **A browser button** that sends the open page to ClipDock and brings its window to the front.
- **Automatic subtitles,** next to the ones authors write.
- **Eleven themes and "match Windows",** chosen from small pictures of the window: Light, Dark, Midnight, Glass, Aurora, Dawn, Dusk, Paper, Matcha, Mocha and Pop. "Match Windows" also takes over the accent colour of Windows.
- **A first start that explains itself.** Four short steps show how ClipDock works. If FFmpeg is missing, a card offers it, shows how far it is, and can pause it and go on from the same byte. Downloads you start meanwhile wait for it and then begin by themselves.
- **Support.** A page with an address to write to, and a way to say thanks.

### Changed

- Failures say what happened and offer the button that helps: update the engine, install FFmpeg or try again.
- A site that does not answer is given up on much sooner, dead addresses are skipped, and `http://` addresses are tried over `https://` first. On some connections that turns a minute into two seconds.
- Playlists open without reading every video first. The sizes follow, a few at a time.
- Short links, such as the ones phones share, are followed before anything else, so they open as what they lead to.
- Reddit posts open much sooner, because ClipDock no longer waits to be refused before it takes the way that works without an account.
- What the mouse is over lights up softly, and nothing keeps a coloured box after a click. Rings are only shown to people who use the keyboard.
- Starting with Windows is off unless you tick it in the installer. If 0.5 turned it on, installing 0.6 turns it off again.
- The installer asks two short pages instead of four, and is light or dark like Windows.
- The program is smaller, because the parts of Qt it never used are left out.

### Fixed

- Continuing a playlist or a caption run no longer saves finished files a second time.
- One private video no longer stops the whole playlist from opening.
- Unlisted videos in a playlist can be chosen.
- Leaving "merge audio" unticked no longer saves a video without sound.
- SRT works on sites that only have VTT.
- The progress bar no longer shows 100% before anything has arrived.
- The size of a YouTube video is the real one. It used to be about twice too large.
- Removing FFmpeg works, a damaged copy is repaired, and closing the window while it downloads no longer breaks it.
- The update prompt no longer claims that a download is running when none is.
- A dropped connection in the middle of a file is retried instead of ending the download.

### Removed

- The ten old themes, the history window (the download list replaces it) and the Fetch button.

## [0.5.3] - 2026-11-15

### Added

- **Skip this version.** The automatic update notice now has a second button that stops ClipDock offering that particular release on later launches. A newer release is still reported, and **Check for ClipDock updates** in the Help menu always answers whatever was skipped. The choice is stored as `update_skip_version` in the settings file.
- **The window reopens where you left it.** Position, size, and maximized state are remembered on close and restored on the next launch. A monitor that has since been unplugged, a malformed value, or a rectangle below the minimum size falls back to the default window instead of opening somewhere unreachable.
- **The last download folder is remembered.** The destination field starts at the folder the last download used, and **Browse** stores the new choice immediately. A folder that has since been deleted is not restored.
- **Links can be dropped onto the window.** One link fills the link field; several switch to **Batch queue** and are appended, with duplicates ignored. A drop only fills a field or extends the queue - it never probes or downloads by itself.

## [0.5.2] - 2026-11-15

### Fixed

- **The automatic update notice appears on every launch again.** The check was limited to one request per calendar day, so a second launch that day stayed silent even when a newer release was waiting - the notice only came back by pressing **Check for updates** in the Help menu. The automatic check now runs once per launch (about 1.5 seconds after the window appears), still obeys the **Check for updates automatically** switch, and still says nothing at all when there is nothing new to report.

## [0.5.1] - 2026-11-15

### Fixed

- **Update downloads from GitHub's current release CDN.** GitHub redirects release assets to `release-assets.githubusercontent.com`, which the download allow-list did not include, so choosing **Download update** ended with "redirected away from GitHub". Any `*.githubusercontent.com` host is now accepted, while lookalike domains are still refused.
- **The automatic update notice appears sooner.** The once-a-day check now starts 1.5 seconds after the window appears instead of 8 seconds.

## [0.5.0] - 2026-11-13

### Changed

- **Best-effort multi-site support.** ClipDock now accepts supported links from popular yt-dlp-supported sites (not YouTube-only). Available formats, quality options, audio, thumbnails, playlists/collections, and captions depend on the site/link, with mixed-site batch queues and per-item error reporting.
- **Manual/author-provided captions only.** Auto-generated/ASR captions are no longer discovered, offered, or saved. Only author-provided/manual caption tracks are available when provided by the source.
- **No-watermark preference when available.** ClipDock silently prefers clean/no-watermark media variants when exposed by a site/extractor. If unavailable, it downloads available media without claiming watermark removal.
- **Photos mode removed.** The unstable Photos workflow has been removed for now. Photo/image-post links are handled only through normal best-effort probing/download behavior where supported.

### Fixed

- **Legacy history/request compatibility.** Older saved requests that referenced removed subtitle-source values are coerced to manual-caption behavior for replay/UI restoration where applicable.

## [0.4.1] - 2026-11-08

A small maintenance build on top of 0.4.0 for local testing: it carries the
post-0.4.0 fixes already on `main` (FFmpeg pinning, CI reliability, and a
regenerated app icon). No user-facing feature changes beyond those fixes.

### Fixed

- **FFmpeg is pinned to a stable, verifiable BtbN build.** The moving
  `latest`/`master` FFmpeg download could change checksums and break fetch/CI.
  0.4.1 pins FFmpeg to a stable BtbN autobuild (`autobuild-2026-11-02-12-51`,
  FFmpeg 9.0.2 GPL win64) with verified archive and binary SHA-256 values.
- **CI fetches verified Windows binaries reliably.** The CI workflow now cleans
  any stale `vendor` contents and runs `tools/fetch_dependencies.py --force`,
  avoiding checksum mismatches from cached/moving artifacts.
- **The checked-in app icon matches the generator.** `assets/app.ico` was
  regenerated so the icon tests and packaged assets stay consistent.

## [0.4.0] - 2026-10-23

One release for the eight things 0.3.0 left undone or got wrong: a download that
stops when YouTube asks for JavaScript, a first Fetch that fails and a second that
works, a progress bar that stalls near 95%, unfinished files left in the folder
you asked for, a Resume offer that ended when the program did, a History window
that could not say whether a job was interrupted or cancelled, an update notice
that could only open a browser, and an FFmpeg install that blamed your connection
for its own failure. No runtime dependency was added; FFmpeg remains the only
downloadable component.

### Added

- **CI that runs the real suite on a clean Windows machine.** Every push to
  `main` and every pull request runs `windows-latest` with Python 3.14, installs
  the two pinned packages, fetches the pinned FFmpeg into `vendor/` with its
  checksum verified (cached by the pins themselves), then runs all 436 tests
  headless. The badge is in the README.
- **An update that installs from inside ClipDock.** When a newer release
  publishes an installer, the offer is a **Download** / **Later** dialog. Download
  fetches the asset over HTTPS from the project's own release path, refuses a
  redirect to any other host, caps the file at 256 MB, requires the advertised
  length, checks the SHA-256 when GitHub publishes one, starts it with
  `/SILENT /NORESTART`, and closes ClipDock so the install can replace it. It is
  refused while a download is running. A release with no installer still opens
  its page; nothing is fetched on the automatic check alone.
- **Resume after the program has been closed.** A job stopped by a close is
  recorded as **Interrupted** rather than cancelled, and the History row offers
  **Resume** from the link and choices it stored. Single videos and playlists are
  re-read first because a stored format number can go stale; a batch restarts
  directly from its links and one quality. The pieces themselves are the ones
  yt-dlp already wrote, so the continuation does not start over.
- **JavaScript runtimes for YouTube's challenge.** The engine looks for system
  Deno, Node, Bun, or QuickJS and hands the ones it finds to yt-dlp, with Deno as
  the declared fallback. This is the difference between "Sign in to confirm
  you're not a bot" on the first Fetch and a working one. It adds no packaged
  runtime.

### Changed

- **The destination folder now holds only finished files.** All unfinished
  pieces go to a hidden `.clipdock-parts` folder inside it (`paths.home` plus
  `paths.temp`, with a relative output template) and that folder is marked hidden
  on Windows. The history and the Resume offer scan it, and they still recognise
  a legacy `.part` left beside the target by an older version.
- **Progress is continuous and 100% means the file exists.** Byte transfer owns
  0–95%, merging or transcoding 96–97%, and 100 is emitted only after the final
  file has been verified. Video and audio byte totals are combined rather than
  each taking a turn at 100, which is what pinned the old bar at the end.
- **The History window was rebuilt around state.** Six chips — Completed, Partly
  saved, Paused, Interrupted, Failed, Cancelled — come before any sentence, a
  header counts them, and the selected row offers Open folder, Resume, or Retry
  as each applies. The same actions are on the context menu. Folding older jobs
  is unchanged.
- **Update text is now truthful.** The automatic check still downloads nothing;
  the notice and the manual dialog no longer claim ClipDock "does not update
  itself" or that no download path exists, because both are false as of this
  release.

### Fixed

- **Fetch failing on the first click and succeeding on the retry.** Transient
  failures (`network_failure`, `rate_limited`, `download_failed`) are retried
  inside the fetch itself; a wrong or unsupported link is not, so a real error is
  still reported on the first attempt.
- **A mid-download cancellation or unexpected exception surfacing as a generic
  failure.** Cancellation is recognised even when yt-dlp or the filesystem raises
  first, and the remaining errors keep their classified message instead of being
  flattened into "something went wrong".
- **FFmpeg install blaming the connection when the connection was fine.**
  Transient causes (429, 5xx, timeout, unreachable, a dropped transfer) are
  retried; 401/403/404 and TLS failures are reported as what they are. The
  "check your internet connection" sentence is now used only for a cause that
  points at the connection.
- **A failed installer download poisoning later history.** The pending-installer
  flag is cleared on failure and cancellation; without that, every later job was
  skipped by the history recorder.
- **Retry was offered beside Resume on a row that should only Resume.** The
  action helpers now apply the same rule as the visible buttons, so a paused job
  with real pieces cannot be restarted from the context menu by mistake.

## [0.3.0] - 2026-10-08

Five fixes and four additions. The additions are the four things asked for after
0.2.0 - Pause, a Start-with-Windows option, an automatic update check, and a
download history - and the fixes are the four findings left open in the backlog
plus one found by testing a build the way a person would. Two of the fixes are
the same finding on two paths: YouTube refuses a small, numerous request with
429, and the code that carried it could not ask again.

### Fixed

- **The frozen executable carried no version resource.** Task Manager, file
  Properties and Windows' installed-programs list showed nothing for
  `ClipDock.exe`, while `ClipDock-Setup.exe` named a version - so the installer
  said what it installed and the program said nothing. `tools\make_version_file.py`
  now generates the resource from `__version__` and the build passes it to
  PyInstaller. It is generated into `build\` rather than committed, because a
  committed copy would be a fifth place for the version to go stale. Verified by
  reading the built **and** the installed executable: both report `FileVersion
  0.3.0`, `ProductName ClipDock`, `OriginalFilename ClipDock.exe`.
- **The "smaller file" refusal gave a reason that was false.** The filter only
  offers H.264, but the message told the user the passed-up streams were WebM
  that would need re-encoding. Measured on two videos they are MP4 containers
  (`ext=mp4`, `av01`) that need no re-encoding at all - they were refused for
  the codec alone. The refusal stands (H.264 for playback compatibility) and the
  ranking is deliberately unchanged, because the HLS variant's higher bitrate is
  real rather than an artefact; what changed is that the message now says which
  stream was passed up and what it would have saved.
- **A throttled caption request was never retried.** yt-dlp cannot retry an
  HTTP 429 on the code path that carries captions, and its `"retries"` option
  buys nothing for it, so one refused request ended the run. The application now
  recognises the rate limit and asks again itself - up to three attempts, 10
  seconds apart and then 30 - instead of handing the request back to something
  that will not retry it.
- **A throttled media or thumbnail request was never retried either.** The same
  reading explained why video downloads looked safe (a fragment failure *is*
  retried by yt-dlp) while a thumbnail was not. The application now waits 60
  seconds and then 120 before trying again, and a continuation picks up the
  part-written file rather than starting it over.
- **The progress bar did not move during a download, and pinned itself at 100%
  before the file was done.** Found by testing a built release the way a person
  would. Two defects, both measured on a real download and both regression-tested.
  *(1) Progress was only delivered when the job ended.* The worker's `progress`
  signal was connected to a plain callable, and that callable only runs after the
  job's thread returns, because the signal is emitted from yt-dlp's fragment
  threads while their parent thread is busy running the job - its event loop
  never reaches the callable until the job is over. Every event of a download
  therefore arrived in one burst at the end (measured on one run: an event took
  from 9.667 s to 20.683 s to be relayed). Fetching details looked fine because
  those events are emitted from the worker's own thread, which is also why the
  headless tests never saw it - the fake engines emit from the worker's thread.
  The `progress` signal is now connected to a small object that lives on the main
  thread, where the bar is; the guard that drops a superseded worker's events is
  unchanged. *(2) yt-dlp's first fragment estimate reported the file already
  downloaded.* Before any fragment completes, the estimate equals the bytes just
  read (measured 712 of 712 bytes), which is 100% - and the clamp that stops a
  retried fragment making the bar jump backward turned that into a permanent
  floor. An estimate that claims the whole file while the download is still
  running is now reported as *unknown* instead of as 100%.

### Added

- **Pause, and a Resume that only appears when it is real.** Pause stops the job
  and keeps everything already downloaded. It is *not* a true pause - yt-dlp has
  no pause primitive - and nothing here claims the continuation picks up at the
  exact byte, because that has not been verified against YouTube. Resume appears
  beside Retry only when a part-written file with real bytes was left by a job
  **this session** stopped, hidden otherwise rather than greyed out, and it
  re-runs the job that was paused rather than whatever is on screen now.
  Closing the program ends the offer.
- **A Start with Windows option in the installer, ticked by default.** The
  label is the consent: while it is ticked, a frameless ClipDock window opens by
  itself at every sign-in. It writes one quoted value under
  `HKCU\...\CurrentVersion\Run`, an upgrade that unticks the box retracts it,
  and uninstall removes it - all three confirmed by a real install, two upgrades
  and an uninstall run on a machine rather than by reading the script.
- **An automatic update check.** Eight seconds after the window appears, once a
  day, asking GitHub whether a newer release exists. It never downloads or
  installs anything, and it is silent when the current release is the newest, so
  on an up-to-date machine it says nothing at all and writes only the date it
  ran. *Help → Check for ClipDock updates* still asks immediately.
- **A download history**, in a window of its own beside Retry, grouped by job
  and newest first: what was requested, which folder it went to, when, and how
  it ended - files, partial, or failed and why. It keeps the request as well as
  the outcome, so a later version can rebuild a job from a record; nothing does
  that yet. Two hundred jobs are kept and *Clear history* erases them behind a
  confirmation, leaving the downloaded files themselves alone.

### Notes and known gaps

- **A paused download is a stop, not a pause**, and whether resuming continues
  at the byte reached has still not been established against the live endpoint.
  Nothing in the program claims otherwise.
- **A 25-language caption batch has never completed** against the live endpoint
  — refused on the first request in 3.9 seconds - so the pacing, the cap and the
  recovery exist because of measured throttling rather than because a full batch
  was watched succeed.
- **A history record cannot yet restart anything.** The request is stored, but
  nothing reads it back, so closing the program still ends a stopped download.

## [0.2.0] - 2026-10-03

Three fixes and three additions, all of which are about the program telling the
truth about what it is doing. The Help menu is new, so the installer now offers a
route back to the FFmpeg offer after you have declined it, and the update check
tells you when a newer ClipDock exists without ever installing one.

### Fixed

- **The Help menu's mark was painted black on every dark theme.** The three dots are filled with the brush rather than stroked, and the fill colour was read from the painter's pen *after* that pen had been replaced with `NoPen` — which does not switch a pen off, it installs a new one, and a new pen's colour is black by default. The dots now take the theme's colour like the three window controls beside them.
- **The progress bar pinned itself at 100% after *Fetch details* and did not move during the download.** Two separate defects, both verified to fail without their fix. The probe's 100% was still in `_progress_value` when the download began, so the clamp that stops a retried fragment making the bar jump backward turned it into a permanent floor; the reset now happens at the start of every operation rather than being left to the previous one's completion. Separately, a superseded worker's progress events were still reaching the bar, and `JobController` now drops them.

### Added

- **A Help menu**, as a menu trigger in the drawn caption strip rather than a native menu bar, which would read as a second frame above a frameless window's caption. Its mark is three filled dots, not a character: a typed `?` is laid out and baseline-aligned by the font, so it sat at a different weight from the three window controls beside it, and a character the font happens to lack draws as a box. A gear was rejected on purpose - a gear promises a preferences page, and this menu is not one. (It also gives the button a real accessible name; a `?` was all a screen reader had to go on.) It carries *Check dependencies again*, which is now the way back to the FFmpeg offer after declining it - previously that meant closing and reopening the program - and *Remove the FFmpeg ClipDock installed*, which limits itself to ClipDock's own copy and never deletes an FFmpeg that belongs to another program.
- **An update check for ClipDock itself.** It reports whether a newer release exists and links to the releases page. It does not download or install anything, and it is on demand rather than run at launch. `core/updates.py` has no download path at all, and a test pins its only two addresses.

### Changed

- **Downloaded filenames no longer carry ` [<video id>]`** - `Alan Walker - Faded [60ItHLz5WEA].mp3` is now `Alan Walker - Faded.mp3`. The id is still added when it is needed: if the clean name is taken, the id-suffixed template is used instead, so two videos with the same title cannot silently report each other as already downloaded.

## [0.1.0] - 2026-10-02

First public release. Everything below is new.

### Added

- **Windows installer** - `ClipDock-Setup.exe`, ~47 MB, built by
  `scripts/build_installer.ps1` with Inno Setup 6. Ordinary Next / Next /
  choose-a-folder sequence.
  - Installs **per user** to `%LOCALAPPDATA%\Programs\ClipDock` and never
    requests administrator rights, not even when launched via Run as
    administrator.
  - Uninstalls from the Start menu and from Apps & Features.
  - Uninstalling removes nothing outside the install directory: FFmpeg lives in
    `%ProgramData%` where other programs may share it, and settings live in
    `%LOCALAPPDATA%`.
  - The first wizard page explains the first-run dependency check and the
    unsigned-installer warning before anything is written to disk.
- **Device-wide FFmpeg detection** - the program searches the whole machine for
  an existing FFmpeg before offering to download one, so a copy already
  installed for any other reason is used and never re-downloaded.
- **First-run dependency check** - runs before the window appears, reports what
  it found, and asks before downloading anything. Declining is a normal answer
  and the program still opens.
- **Shared FFmpeg install** - installed once to `%ProgramData%` for the whole
  machine rather than per user or per program, so a second install of ClipDock,
  or any other tool, reuses it.
- Subtitle download in `.srt` and `.vtt`.
- Batch queue with per-item stream and quality preferences.
- MP3 conversion with cover art.
- Light and dark themes, plus the choice of either.
- Open-folder and play-after-download actions.

### Notes and known gaps

- **The installer is not code-signed.** Windows SmartScreen will warn about an
  unknown publisher on a machine that has not seen the program before. This is
  expected, and the installer explains it on its first page. A signing
  certificate was deliberately not purchased.
- **Some videos will not download.** YouTube presents a JavaScript challenge for
  certain requests, and solving it needs a JavaScript runtime (Deno or Node)
  that is not bundled - it would cost far more than it is worth. The program
  detects this and says so plainly instead of failing silently. `yt_dlp_ejs`
  and `curl_cffi` are absent from the bundle by design.
- No runtime dependency beyond PySide6 and yt-dlp; both are bundled. FFmpeg is
  the only thing ever downloaded, and only after asking.

[Unreleased]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.5.3...v0.6.0
[0.5.3]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Abdalllah10Ahmed/ClipDock/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Abdalllah10Ahmed/ClipDock/releases/tag/v0.1.0