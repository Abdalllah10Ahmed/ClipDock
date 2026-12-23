"""Starting ClipDock, and the few things it can do without a window."""

from __future__ import annotations

import os
import sys
import tempfile


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["--engine-check"] and len(arguments) == 2:
        # Runs in a process of its own to try out a new yt-dlp.  Qt is not
        # needed for that, so it is not imported.
        from .core.ytdlp import run_check

        return run_check(arguments[1])

    from .core.browser_button import link_from

    if "--check" in arguments:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        with tempfile.TemporaryDirectory(prefix="clipdock-check-", ignore_cleanup_errors=True) as folder:
            # Settings and history belong to the person, not to a build.
            os.environ["LOCALAPPDATA"] = folder
            from .gui.app import self_check

            return self_check("--allow-missing-ffmpeg" in arguments)

    from .gui.app import run

    return run(next((found for argument in arguments if (found := link_from(argument))), ""))


if __name__ == "__main__":
    raise SystemExit(main())
