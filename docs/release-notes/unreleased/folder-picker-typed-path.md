## The folder picker no longer selects the previous folder when you type a new path

In the browser version, typing a path in the folder picker and confirming before the list had refreshed silently selected the folder you were in before. The confirm button now waits for the folder to load, and a path you typed without pressing Enter is opened first. If the folder cannot be opened, the picker stays open and says why.
