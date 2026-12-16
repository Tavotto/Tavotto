## The edit assistant fixes its own malformed edits instead of skipping them

When the edit assistant wrote an edit in a form the canvas does not accept, for example a font size wrapped in an extra style field or a fill colour on a text object, that edit was dropped and listed as not done. The assistant now gets the rejected edits back with the reason and tries once more. The corrected answer is used only if it fixes more of these errors and keeps every edit that already worked; otherwise the first answer is kept, and nothing fails if the second request does not come back.
