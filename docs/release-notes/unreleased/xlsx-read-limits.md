## Large Excel workbooks are read instead of being refused

Excel files larger than 5 MB, with more than 100,000 rows, or with many embedded charts were refused as too large, even when the computer could easily read them. The limit now follows the computer's memory, so such workbooks are read normally. A workbook that is still too large for the computer is refused with a message suggesting to save it as CSV, which can be read up to 500 MB.
