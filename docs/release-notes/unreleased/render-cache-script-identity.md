## Scripts with similar names in one project no longer show each other's figure

When a project held scripts whose names differed only by punctuation, such as `series 1.py` and `series_1.py`, or very long names sharing the same beginning, Tavotto could reuse the same cache folder for both and display the wrong figure. Each script now gets its own cache folder, so every figure you open is the one its script drew.
