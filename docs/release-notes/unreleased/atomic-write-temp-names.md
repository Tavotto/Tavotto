## Saving into deeply nested Windows folders no longer fails on the temporary file

When Tavotto created a new file that must not overwrite an existing one, it staged the bytes under a temporary name that itself received a second temporary suffix. In a deeply nested folder on Windows this longer name could exceed the path limit and the save failed. Both kinds of save now share one temporary file with a single suffix. If a leftover temporary file with the same name already exists, Tavotto picks the next name instead of overwriting it.
