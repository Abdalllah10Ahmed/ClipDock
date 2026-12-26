<div align="center">

<img src="docs/logo.png" width="96" alt="">

# ClipDock

**Paste a link, get the file.**<br>
A free Windows app that saves videos, music, photos, subtitles and playlists from the web.

[![CI](https://github.com/Abdalllah10Ahmed/ClipDock/actions/workflows/ci.yml/badge.svg)](https://github.com/Abdalllah10Ahmed/ClipDock/actions/workflows/ci.yml)
[![Downloads](https://raw.githubusercontent.com/Abdalllah10Ahmed/ClipDock/badges/downloads.svg)](https://github.com/Abdalllah10Ahmed/ClipDock/releases)
[![Latest release](https://img.shields.io/github/v/release/Abdalllah10Ahmed/ClipDock)](https://github.com/Abdalllah10Ahmed/ClipDock/releases/latest)
[![Licence](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Platform: Windows 10/11](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6)

### [Download for Windows](https://github.com/Abdalllah10Ahmed/ClipDock/releases/latest/download/ClipDock-Setup.exe)

[Website](https://getclipdock.github.io/) &nbsp;·&nbsp; [What is new](https://github.com/Abdalllah10Ahmed/ClipDock/releases/latest) &nbsp;·&nbsp; [Which sites work](docs/SITES.md) &nbsp;·&nbsp; [Support](#support)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshot-dark.png">
  <img src="docs/screenshot.png" alt="ClipDock with a video ready to download, and the list of downloads below it">
</picture>

## What it does

- **Knows what you pasted.** A video, a song, a photo album, a playlist, a channel or a whole message with links in it: ClipDock works it out and shows the title, the picture, the size and one quality picker.
- **Saves it the way you want.** Video as MP4, sound as MP3 with tags and cover art, subtitles as SRT or VTT, or just the thumbnail.
- **Saves photos at full size.** From a post, an album or any web page, in the largest version the site has. Keep the original, or have it as JPG or PNG.
- **Saves only the part you need.** Type 1:20 to 2:45 and that is what you get.
- **Goes on where it stopped.** Several downloads run at once, and each can be paused and continued from the same byte, even after a restart. The few sites that do not allow that are named.
- **Keeps up with the sites.** They change every few weeks. ClipDock can update its download engine without a new version of the app.
- **Sits in your browser.** One button sends the page you are looking at to ClipDock.

| Photos, one by one or all of them | A playlist, with the size of every video |
| :---: | :---: |
| ![The photos of a post, four of five ticked](docs/screenshot-photos.png) | ![A playlist of nine videos with their sizes](docs/screenshot-playlist.png) |
| **Several downloads at once** | **The first start explains itself** |
| ![Downloads that are running, paused and finished](docs/screenshot-downloads.png) | ![The first start, with the offer to download FFmpeg](docs/screenshot-first-start.png) |

## How to use it

1. Copy a link in your browser.
2. Press Ctrl+V in ClipDock. It reads the link by itself.
3. Pick a quality if you like, and press **Download**.

Want to try it first? [The website](https://getclipdock.github.io/) has a model of the window that works in your browser, with nothing to install.

## Twelve looks

From calm to loud, and one that follows Windows. You choose from pictures, in Settings.

![The twelve themes: Match Windows, Light, Dark, Midnight, Glass, Aurora, Dawn, Dusk, Paper, Matcha, Mocha and Pop](docs/screenshot-themes.png)

## Install

[Download ClipDock-Setup.exe](https://github.com/Abdalllah10Ahmed/ClipDock/releases/latest/download/ClipDock-Setup.exe) and run it. It installs for you only and does not need an administrator. You need Windows 10 or 11, 64-bit; the Glass theme needs Windows 11.

- **Windows warns about it,** because the installer is not signed: certificates cost money every year. Choose **More info**, then **Run anyway**.
- **FFmpeg** joins video with sound and makes MP3s. If your computer does not have it, ClipDock offers to download it on the first start (186 MB, once).
- **Already have ClipDock?** Version 0.3 and newer tell you about this one when you open them. Your settings and your list of downloads stay.

## Which sites work

Most of them. ClipDock uses [yt-dlp](https://github.com/yt-dlp/yt-dlp), which knows over a thousand sites, and looks for the video in the page itself when yt-dlp has no answer. [This list](docs/SITES.md) has the sites that were tried with a real link, what worked, and what did not.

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

A question, an idea, or a site that does not work? [Fill in a short form](https://github.com/Abdalllah10Ahmed/ClipDock/issues/new/choose), or write to [abdallah10ahmed10@gmail.com](mailto:abdallah10ahmed10@gmail.com).

ClipDock is free and has no adverts. If it is useful to you, you can support it [with PayPal](https://paypal.me/AbdallahAhmed011). Both are in the app as well, under **Support**.

## What it sends, and where

ClipDock has no account, no adverts and no tracking. It connects to the site you paste a link from, to GitHub and PyPI to look for new versions (you can turn that off), and to the same two when you let it update itself, its engine or fetch FFmpeg. The log keeps error types, never links or titles.

## For developers

You need Python; 3.14 is what it is tested with.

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

## Fair use

Only save what you have the right to save. ClipDock does not get around copy protection, paywalls or private accounts.

MIT licensed, see [LICENSE](LICENSE). The parts it is built on have [their own licences](dev/THIRD_PARTY_NOTICES.md).
