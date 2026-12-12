## On Windows, the onboarding example now saves its figure snapshots correctly

The sample figures that open during first-run onboarding were being shipped on Windows with their line endings changed, so Tavotto could not verify their stored snapshots and the example could not keep an export-quality SVG snapshot. The files are now kept byte-for-byte as built.
