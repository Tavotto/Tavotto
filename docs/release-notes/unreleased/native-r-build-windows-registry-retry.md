## Run with R no longer fails on Windows when the project registry is briefly in use

On Windows, *Run with R* could occasionally stop at the step that hands the figure to the canvas with the error `replace_failed`, usually when antivirus software or another Tavotto window was reading the project's `tavotto_registry.json` at that moment. Tavotto now waits briefly and tries again, re-reading the registry each time so that changes made by another window are kept, and only reports the error if the file is still in use after about a second.
