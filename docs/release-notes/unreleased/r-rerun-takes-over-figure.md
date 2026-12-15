## Running an R script again now replaces its previous figure

When you ran the same R script again with "Run in R" (including the automatic re-run after an AI repair), the figure on the canvas could stay the old one and a card said the figures belong to another running session. The new run now takes over the figures from your earlier run of the same script. When the AI repair fixes the Rscript path, it also keeps the stable `Rscript` link (such as `/opt/homebrew/bin/Rscript`) instead of a version-numbered folder that breaks after `brew upgrade r`, and its example paths now match your system.
