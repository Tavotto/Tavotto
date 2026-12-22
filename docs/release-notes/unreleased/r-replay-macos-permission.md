## Saving edits to an R figure no longer fails at the last step on macOS

When an edited ggplot2 figure was replayed from its R script, macOS could briefly refuse to stop the finished R process group. Tavotto treated this as a failure and the save was rejected even though the replay had completed. Tavotto now checks that the process group has actually exited before continuing, and still reports an error if any R process is left running.
