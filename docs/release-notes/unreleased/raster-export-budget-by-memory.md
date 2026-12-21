## Large PNG and TIFF exports no longer stop at 100 million pixels

Exporting a figure as a bitmap, or writing changes back to an original PNG, used to fail for anything over 100 million pixels (for example 12934 × 8050 at 600 dpi), with a message asking you to lower the resolution. The limit now follows your computer's memory: on a machine with 8 GB of RAM, PNG and TIFF exports of more than a billion pixels go through. Tavotto still stops an export your computer cannot hold, and WebP and JPEG still stop where the format itself does (16383 and 65500 pixels per side).
