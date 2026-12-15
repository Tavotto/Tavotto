## Codex plugin uses the desktop app when an older Tavotto is on PATH

If an old pipx-installed Tavotto was left on your PATH, the Codex plugin used to pick it over the desktop app and quietly lose tools such as `tavotto_share_review`. The plugin now hands over to the newer desktop app engine on the same machine, and the health check reports a one-line fix when it cannot.
