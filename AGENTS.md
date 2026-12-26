# For AI assistants

Read [PROJECT.md](PROJECT.md) before anything else: what ClipDock is, where it stands, how to run and test it, and what the owner has decided. [dev/ARCHITECTURE.md](dev/ARCHITECTURE.md) explains how the code works.

The rules that matter most:

- **Upload nothing without the owner's yes.** That means no push, no tag, no release and no change to settings on GitHub.
- **Commits carry the owner's name only.** No "Co-Authored-By" lines and no mention of AI tools, also not in pull requests or release notes.
- Talk to the owner in short, simple English, and say plainly what was not checked.
- The program is for everyday users: short words, calm looks, no adverts, no tracking, no logins.
- Keep all seven modes, the installer's file name and its `ProductAppId`.
- Run the tests before you call something done: `.\.venv\Scripts\python.exe -m unittest discover -s tests -t .` After a push, wait until they pass on GitHub too.
- Do not run a build or the installed ClipDock against the owner's own settings; set `LOCALAPPDATA` to a scratch folder first.
- Scratch files go into `build`, which Git ignores, and are deleted when you are done.
- When something changes, update "Where it stands" in PROJECT.md and `dev/CHANGELOG.md`, and look whether the website still says the truth. It is in `website`, with a Git of its own.
