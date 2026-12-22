## Data files with a units row under the header are no longer marked "not sure"

A CSV or text table whose first row holds the column names and whose second row holds bare units (for example `time,temperature,pressure` followed by `s,K,kPa`) was read correctly but still flagged as not recognized with certainty in the Data panel, which made it look unreadable. Such files are now recognized directly, with the units carried into the axis labels as before. Files that start with description lines, or whose header is ambiguous, are still flagged for you to confirm.
