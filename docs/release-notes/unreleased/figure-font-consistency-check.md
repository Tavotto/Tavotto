## New check for figures that use different fonts

The pre-submission check now points out when the figures in one layout use different body fonts, for example a Matplotlib figure in Times New Roman next to an R figure in Helvetica. It is a suggestion by default and becomes a warning when the selected style or journal specifies a font. Font names that differ only in case, spacing or a PostScript suffix, such as "Times New Roman" and "TimesNewRomanPSMT", count as the same font.
