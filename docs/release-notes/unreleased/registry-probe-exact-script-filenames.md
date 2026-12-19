## Registry probe preserves spaces in script filenames

When a project contains both ` plot.py` and `plot.py`, probing the first script now keeps its leading space. The registry probe runs the selected file and records its exact name.
