# ClipDock

Paste a link, get the file. ClipDock is a Windows app that saves videos, music, photos, subtitles and playlists from the web.

[![CI](https://github.com/Abdalllah10Ahmed/ClipDock/actions/workflows/ci.yml/badge.svg)](https://github.com/Abdalllah10Ahmed/ClipDock/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/Abdalllah10Ahmed/ClipDock)](https://github.com/Abdalllah10Ahmed/ClipDock/releases/latest)
[![Licence](https://img.shields.io/github/license/Abdalllah10Ahmed/ClipDock)](LICENSE)

![ClipDock with a video ready to download](docs/screenshot.png)

## What it does

- **Knows what you pasted.** A video, a song, a photo album, a playlist, a channel or a whole message with links in it: ClipDock works it out and shows the title, the picture, the size and one quality picker.
- **Saves it the way you want.** Video as MP4, sound as MP3 with tags and cover art, subtitles as SRT or VTT, or just the thumbnail.
- **Saves photos at full size.** From a post, an album or any web page, in the largest version the site has. Keep the original, or have it as JPG or PNG.
- **Saves only the part you need.** Type 1:20 to 2:45 and that is what you get.
- **Never starts over.** Several downloads run at once, and each one can be paused and continued from the same byte, even after a restart.
- **Keeps up with the sites.** They change every few weeks. ClipDock can update its download engine by itself, without a new version of the app.
- **Sits in your browser.** One button sends the page you are looking at to ClipDock.

![Twelve looks, from Midnight to Pop](docs/screenshot-themes.png)

<details>
<summary>More pictures</summary>

![The photos of a post](docs/screenshot-photos.png)
![A playlist](docs/screenshot-playlist.png)
![Several downloads](docs/screenshot-downloads.png)
![The first start](docs/screenshot-first-start.png)

</details>

## Install

Download `ClipDock-Setup.exe` from the [latest release](https://github.com/Abdalllah10Ahmed/ClipDock/releases/latest) and run it. It installs for you only and does not need an administrator.

- The installer is not signed, because certificates cost money every year. Windows will say it does not know the publisher; choose **More info**, then **Run anyway**.
- Joining video with sound, and making MP3s, needs FFmpeg. If your computer does not have it, ClipDock offers to download it on the first start (186 MB, once).
- Already have an older ClipDock? It tells you about the new version when you open it. Your settings and your list of downloads stay.

Windows 10 or 11, 64-bit. The Glass theme needs Windows 11.

## Which sites work

Most of them. ClipDock uses [yt-dlp](https://github.com/yt-dlp/yt-dlp), which knows over a thousand sites, and looks for the video in the page itself when yt-dlp has no answer. [docs/SITES.md](docs/SITES.md) lists the sites that were tried with a real link, what worked, and what did not.

These do not:

- **Netflix, Spotify, Disney+ and similar.** They encrypt everything (DRM). ClipDock says so and stops.
- **Private, members-only and 18+ posts** only open for people who are logged in, and ClipDock does not log in anywhere.
- **Sites that test for a real browser**, such as IMDb or Newgrounds, turn ClipDock away.
- **Live streams** can be saved once they have ended.
- **Photos are never larger than what the site hands out.** Instagram, for example, makes every photo smaller when it is uploaded, and nobody can get the lost part back.

When a link fails, ClipDock says why, and offers the thing that helps if there is one.

## The browser button

Settings, **Browser button**, **Set up** opens a page with a bookmark to drag into your bookmarks bar, and a small extension for Chrome, Edge and Brave. The page is only read, never saved, until you press Download.

## Support

A question, an idea, or a site that does not work? Write to [abdallah10ahmed10@gmail.com](mailto:abdallah10ahmed10@gmail.com).

ClipDock is free and has no adverts. If it is useful to you, you can support it [with PayPal](https://paypal.me/AbdallahAhmed011). Both are in the app as well, under **Support**.

## What it sends, and where

ClipDock has no account, no adverts and no tracking. It connects to the site you paste a link from, to GitHub to look for new versions (you can turn that off), and to PyPI or GitHub when you let it update the engine or fetch FFmpeg. The log keeps error types, never links or titles.

## Run it from source

You need Python 3.11 to 3.14.

```powershell
git clone https://github.com/Abdalllah10Ahmed/ClipDock.git
cd ClipDock
.\scripts\setup.ps1
.\scripts\run.ps1
```

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .   # tests, offline
.\.venv\Scripts\python.exe tools\check_sites.py                 # one real link per site
.\scripts\build_installer.ps1                                   # dist\ClipDock-Setup.exe
```

[PROJECT.md](PROJECT.md) is the place to start: what has been decided and where things stand. [dev/ARCHITECTURE.md](dev/ARCHITECTURE.md) explains how the code works, and [dev/CHANGELOG.md](dev/CHANGELOG.md) what changed.

## Please

Only save what you have the right to save. ClipDock does not get around copy protection, paywalls or private accounts.

MIT licensed, see [LICENSE](LICENSE). The parts it is built on have [their own licences](dev/THIRD_PARTY_NOTICES.md).
