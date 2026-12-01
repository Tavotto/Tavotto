## "Check again" no longer stays stuck on a package that has since been installed

When a script stopped halfway because a package was missing, and that package was then installed into the Python environment in use (by "Fix it with your AI", or by you in a terminal), checking again now notices it is there and lets you run the script once more. Before, Tavotto kept showing the earlier missing-package result, and "Fix it with your AI" could not finish verifying its repair.
