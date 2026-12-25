# Histogram samples with hand-set bins

Origin rebins `CornerHist`, `CornerHist-stored-counts` and `raincloud` each time it opens
them, so Tavotto refuses the originals. The browser tests need files that open: these are
the same OriginLab samples with the automatic-bin flag cleared, written by
`tests/support/originbins.py`. `tests/test_origin_histogram_bins.py` checks that they stay
byte-identical to what it writes.

They carry nothing the originals in `tests/fixtures/origin/originlab` do not already carry.
The MIT licence next to those originals applies here too.
