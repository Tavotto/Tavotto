## Cropped photos and annotations stay aligned on export

A cropped or flipped photo could shift by a pixel in PNG or TIFF, especially after a quarter turn or when adding margins. The canvas, preview and export now use the same crop edges. The preview also keeps clipping masks, wrapped labels and separate edits to copies of the same figure, including objects beyond the first 40 in a layout.

After you rebuild a script, the preview and export follow the updated figure on the canvas even when the original PDF on disk has not changed.

The Export dialog shows when images or formulas are still loading. If loading fails, you can retry the preview without starting an export.

Photos with different horizontal and vertical resolutions keep their original detail in PNG and TIFF. Rotating a photo by a quarter turn also swaps its resolution tags.

Composed exports use the photo’s embedded color profile or PNG transfer curve to match the sRGB preview. High-bit-depth PNGs keep their transparent areas, and grayscale TIFFs open in either byte order.
