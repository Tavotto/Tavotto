## AI repair recognizes common R setup problems

When *Fix with AI* repairs *Run with R*, it now recognizes five common R setup situations and tells you about them in one sentence before suggesting the next step: an install lock left in the package library by an interrupted install, a package library that cannot be written to, a package library path with non-English characters on Windows, an R that can only build packages from source (such as Homebrew's R on macOS, where installs can take ten minutes or more), and an R on macOS that cannot open the Cairo PDF device because XQuartz is missing.
