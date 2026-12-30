<img src="icon.png" width="64" alt="">

# Vertigo Strategies

The Vertigo Strategies portfolio app, for Windows and Mac. This repository is only the download page: it holds the
installers, not the app's code, which is private.

| Computer | Download |
|---|---|
| Windows | [Vertigo-Strategies-Setup.exe](../../releases/latest/download/Vertigo-Strategies-Setup.exe) |
| Mac (Apple silicon) | [Vertigo-Strategies.dmg](../../releases/latest/download/Vertigo-Strategies.dmg) |

**First open.** The app isn't signed by Microsoft or Apple yet, so the computer asks once:

- **Windows:** "Windows protected your PC" → **More info** → **Run anyway**. It installs for your user only.
- **Mac:** open the .dmg and drag Vertigo Strategies into **Applications**, then **System Settings → Privacy &
  Security → Open Anyway**.

**Signing in.** On first open the app makes you a key and a code for your authenticator app; after that it asks for
both each time it opens. Your data stays on your computer: nothing is uploaded, and a new install starts empty.

**It keeps itself current.** A newer build downloads in the background and installs when you close the app, or
straight away with **Restart to update**. Each download is checked against the `update.json` in its release first.
