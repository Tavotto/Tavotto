## Fix a figure that won't open, from your editor's AI

When a figure fails to open because a package or a data file is missing, the AI in your editor can now repair it the same way Tavotto's own repair does. It looks at the run report, then asks you before it installs anything, switches environments or runs a command, and it never edits your script. The logs and file contents it reads while repairing are passed to the AI you use in your editor.

If the Tavotto window and the AI in your editor try to install into the same Python environment at the same time, Tavotto now waits for the first installation to finish instead of running both at once. You can cancel the wait at any time.
