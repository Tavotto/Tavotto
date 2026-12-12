## Exporting a script-backed bitmap no longer leaves Type 3 fonts in the PDF

When a canvas figure was a script-backed PNG and the export swapped it for the script's own vector PDF, that PDF was embedded as is. If the script saved it with matplotlib's default Type 3 fonts (typical for Chinese labels and math text), the exported PDF still contained Type 3 fonts even though the dialog said the figure had been redrawn. The export now checks the swapped-in PDF as well and redraws it from the script before exporting, so the result no longer contains Type 3 fonts.
