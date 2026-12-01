## Data-to-figure recognises data files by their content

- Data files are no longer found by file extension alone. A file such as `run.out`, `result.log`, `scan.res`, a file with no extension at all, or one with an unusual extension now appears in the data list when it holds a regular table of numbers (space, comma or tab separated, with or without a `#` comment header). An Excel workbook saved under a different extension is read as a workbook.
- Notes, source code, Markdown, web pages, images, empty files and other things that are not tables are still left out, without any error. A file with only one column of numbers is not listed either. Files with a known data extension (`.csv`, `.txt`, `.dat`, `.xlsx` and the rest) behave exactly as before.
- Tavotto looks only at the beginning of each unfamiliar file, and checks at most 200 of them in one folder; if a folder has more, the list says it was not read to the end.
