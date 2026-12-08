## Panel labels added by the labelling tool no longer trip the font check of the default publication profile

The (a), (b), (c) labels added by the labelling tool were always set in a sans-serif font, so a profile that only accepts serif fonts, such as the default group publication profile, flagged every new label as "font substituted" on the first export. New labels now follow the font of the active profile (still bold); when the profile does not restrict fonts they stay sans-serif bold as before. Existing labels are unchanged.
