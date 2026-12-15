## Submission check no longer fails on its first run

Running Submission check right after exporting could end with "the canvas was changed during the check" even though you had not touched the canvas; a second run then worked. A background autosave no longer counts as an edit, while real edits during the check are still reported.
