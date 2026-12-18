## Scripts that call plt.show() reopen the way they last ran

When a script that calls `plt.show()` ran successfully outside the safe runner, Tavotto now remembers what it read and goes straight to the same way of running next time, instead of trying the safe runner first.
