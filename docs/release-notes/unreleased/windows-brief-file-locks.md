## Figures and converted scripts are kept when a file is briefly in use on Windows

On Windows, another program reading a project file at the wrong moment could make a successful run finish without its figure, or mark a finished script conversion as failed. Tavotto now waits briefly and tries again.
