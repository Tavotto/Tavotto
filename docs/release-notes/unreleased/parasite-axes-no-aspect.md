## Twin axes from `host_subplot` no longer offer an aspect ratio that breaks the plot

On a parasite (twin) axes made with `host_subplot(...).twinx()`, the aspect-ratio control did nothing on older Matplotlib and, from Matplotlib 3.10.1, squeezed the twin axes into a thin strip detached from its host. The control is now offered only on the host subplot; the twin follows the host, and the inspector says why the control is missing.
