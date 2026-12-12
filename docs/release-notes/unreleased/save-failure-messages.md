## Save failures now say what went wrong and what to do

When saving failed because the disk was full, the folder was read-only, or another program was holding the file, the error showed a raw `{{reason}}` placeholder (and, in the response body, the full path of your file). The message now names the cause in one sentence — "There isn’t enough disk space, so nothing was saved", "This folder doesn’t allow writing…", or "The file is locked by another program…" — and no longer contains a path.
