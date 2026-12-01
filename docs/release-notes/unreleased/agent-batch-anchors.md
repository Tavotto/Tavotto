## Agents can draw bigger diagrams, region by region

An agent can now add up to 80 pieces to a diagram frame in one step (it used to be 24), and a later step can attach arrows, labels and shapes to things that are already on the canvas by their layer or group name. That lets it build a complicated schematic one region at a time and have each region line up with the last, without cramming everything into a single request. If two layers share a name the agent is told which name is ambiguous instead of guessing.
