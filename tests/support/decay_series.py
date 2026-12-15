"""Six fixed, separately identifiable decay series for the hot edit budget."""

import matplotlib.pyplot as plt
import numpy as np


def main():
    x = np.linspace(0, 30, 301)
    fig, ax = plt.subplots(figsize=(5.2, 3.4))
    for tau in (2, 4, 6, 8, 12, 16):
        ax.plot(x, np.exp(-x / tau), label=f"{tau} s")
    ax.set_title("Exponential decay", fontsize=10)
    ax.set(xlabel="Time (s)", ylabel="Fraction remaining", xlim=(0, 30), ylim=(0, 1))
    ax.legend(title="Time constant", loc="upper right")
    fig.savefig("decay_series.pdf")


if __name__ == "__main__":
    main()
