## Preparing the built-in Python from two windows at once no longer fails

On Windows, if two Tavotto processes (for example the desktop app and an AI editor plugin) prepared the built-in Python at the same moment, one of them could report that the download was invalid. Now, when another process has already finished preparing it, Tavotto uses that copy instead of showing an error.
