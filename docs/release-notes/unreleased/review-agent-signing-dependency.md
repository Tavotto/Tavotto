## Clearer error when an Agent cannot sign a review share

If the Python that runs Tavotto's Agent connection lacks a required package (PyNaCl), sharing a review from an Agent used to fail with a generic "client error". The Agent now gets a specific message before anything is sent, explaining what is missing and how to fix it.
