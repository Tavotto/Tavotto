## AI editors can now fix scripts that ask for arguments or keyboard input

When a script stopped because it needed command-line arguments, an environment variable or answers typed at the keyboard, an AI editor connected through Tavotto used to write a stand-in script instead of fixing the real one. Tavotto now points it to the project's run settings, and those settings accept the answers a script reads with `input()` as well. The AI shows you what it will save, you can undo it in one step, and your own script is never edited.
