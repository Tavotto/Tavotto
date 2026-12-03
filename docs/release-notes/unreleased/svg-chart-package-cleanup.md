## Avoid transient chart package export failures on Windows

Exporting a portable chart package now retries temporary directory cleanup when Windows reports that the staging directory is still nonempty.
