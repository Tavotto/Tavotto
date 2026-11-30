## Figures build fast again when Matplotlib's font cache has lost its default font

On some machines Matplotlib's font cache no longer lists its default font, DejaVu Sans. Tavotto repairs this for each run without touching your cache, but the repair re-scanned every font on the system, which on macOS added about 20–30 seconds to every figure build. Tavotto now restores the missing font from Matplotlib's own font folder, so a build takes seconds again. A full system rescan happens only if that is not enough.
