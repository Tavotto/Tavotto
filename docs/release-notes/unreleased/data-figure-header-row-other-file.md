## Data to Figure: a header row set for one file no longer breaks another file

After a header row had been chosen for one data file, opening a different, perfectly readable file in the same folder could fail with "some rows do not have the same number of columns as the header" and offer no figures, because the first file could not be read with its chosen row. A header row that does not work now only affects the file it was chosen for.
