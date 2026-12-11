## Input files edited right as a run starts are now noticed

If a data file had only just been saved when a script started, and was changed again within the same instant, Tavotto could miss the change and treat the run's inputs as unmodified. It now waits a few milliseconds in that case so the change is caught.
