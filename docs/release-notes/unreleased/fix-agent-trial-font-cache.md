## The repair assistant's test runs no longer rescan every system font

Each time the repair assistant test-ran your script, matplotlib started with an empty font cache and rescanned all installed fonts, which on a Mac kept one processor core fully busy for about 13 seconds per run. Test runs now reuse the font cache your environment already has, so they start right away.
