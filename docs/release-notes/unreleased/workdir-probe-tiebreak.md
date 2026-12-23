## Scripts that read data next to themselves no longer ask which folder to run in

When a script looks for files such as `*.csv` and both the project folder and the script's own folder contain matching but different files, Tavotto now runs it in the script's folder without asking, as Python itself would, and notes this in the run record. If the matches are the same file, or the situation is otherwise unclear, you are still asked.
