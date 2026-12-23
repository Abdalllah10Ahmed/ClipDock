# Third-party notices

ClipDock's own code is MIT licensed (see `LICENSE`). That does not cover the parts below, which keep their own licences. Passing on the installer means passing these on too. The full texts come with each package, and are linked here.

## In the installer

| Part | Version | Licence |
| --- | --- | --- |
| [Python](https://www.python.org/) | 3.14 | PSF-2.0 |
| [PySide6 Essentials and Qt](https://www.qt.io/qt-for-python) | 6.11.2 | LGPL-3.0 |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | 2026.12.12 | Unlicense |
| [yt-dlp-ejs](https://github.com/yt-dlp/ejs) | 0.9.0 | Unlicense; includes Meriyah (ISC) and Astring (MIT) |
| [QuickJS-ng](https://github.com/quickjs-ng/quickjs) | 0.18.0 | MIT |
| [curl_cffi](https://github.com/lexiforest/curl_cffi) and [curl-impersonate](https://github.com/lexiforest/curl-impersonate) | 0.17.1 | MIT; includes curl (curl licence), BoringSSL (Apache-2.0, ISC and OpenSSL), nghttp2 (MIT), zlib, Brotli (MIT) and Zstandard (BSD-3-Clause) |
| [Requests](https://github.com/psf/requests) | 2.34.2 | Apache-2.0 |
| [urllib3](https://github.com/urllib3/urllib3) | 2.8.1 | MIT |
| [certifi](https://github.com/certifi/python-certifi) | 2026.10.23 | MPL-2.0 |
| [charset-normalizer](https://github.com/jawah/charset_normalizer) | 3.5.3 | MIT |
| [idna](https://github.com/kjd/idna) | 3.20 | BSD-3-Clause |
| [Brotli](https://github.com/google/brotli) | 1.2.1 | MIT |
| [PyCryptodomex](https://github.com/Legrandin/pycryptodome) | 3.24.2 | BSD-2-Clause and public domain |
| [websockets](https://github.com/python-websockets/websockets) | 17.4 | BSD-3-Clause |
| [cffi](https://github.com/python-cffi/cffi) | 2.1.1 | MIT |
| [Lucide](https://lucide.dev/) icons | 1.96.0 | ISC; some from Feather (MIT) |
| [PyInstaller](https://pyinstaller.org/) bootloader | 6.22 | GPL-2.0 with an exception for the programs it packs |

**Qt is LGPL.** Its files are ordinary DLLs in `_internal\PySide6`, so they can be replaced with another build of the same version. The source is at <https://download.qt.io/official_releases/QtForPython/>.

yt-dlp can also use Mutagen, which is GPL. ClipDock does not need it, so it is left out of the installer.

## Downloaded when you ask for it

| Part | Version | Licence |
| --- | --- | --- |
| [FFmpeg](https://ffmpeg.org/) | 9.0.2, `n9.0.2-39-g7adfbe40dc`, win64 build by [BtbN](https://github.com/BtbN/FFmpeg-Builds) | GPL-3.0-or-later |
| Newer yt-dlp and yt-dlp-ejs | whatever PyPI has | as above |

FFmpeg is a program of its own that ClipDock starts; it is not linked into ClipDock. Both downloads are compared with a SHA-256 checksum first. Installers built with `-Full` contain FFmpeg, and then its licence applies to passing them on as well.

## What you save

None of this gives you rights to other people's videos and music. That is between you and them.
