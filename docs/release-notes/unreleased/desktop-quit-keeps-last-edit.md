## Quitting with ⌘Q no longer loses your last edit

In the desktop app, an edit made in the second before you quit with ⌘Q (macOS) or **File → Quit** (Windows) could be lost, because the app exited before autosave ran. Tavotto now saves that edit before it quits, without asking you anything. If saving is slow or fails, the app still quits within about five seconds instead of hanging. Quitting from the Dock, or by logging out or shutting down, is not covered yet: those still rely on the regular one-second autosave.
