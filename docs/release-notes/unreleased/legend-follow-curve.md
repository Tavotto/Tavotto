## Fixing a legend entry that no longer matches its curve

When a legend entry's marker or line was restyled in the script to look like another series, the problem list now offers "Make the legend follow the curve" on that entry. It removes the entry's separate styling so it follows the curve it actually stands for, and one undo restores it. The button is shown only when the curve it will follow is the one the legend entry was created from; it is never part of "Fix all".

Tavotto now also trusts the curve a legend entry was actually created from over a guess based on how it looks. As a result, when you open an older figure, a legend entry that had been set to follow a curve but was matched to the wrong one will now follow the correct curve, so its marker or line may look different from before.
