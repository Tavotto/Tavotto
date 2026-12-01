## Labels an agent places no longer land on top of things

When an agent attaches a label to a part of a diagram without saying exactly where, Tavotto now picks a spot beside it that doesn't overlap anything else: it tries each side, then moves further out with a thin leader line, and if nothing fits it tells the agent which label is blocked by what instead of silently stacking them. Labels the agent positions explicitly stay exactly where it put them.
