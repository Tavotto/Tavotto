## Installing with pip works on Intel Macs again

On Intel Macs, `pip install tavotto` no longer tries to compile pikepdf from source, which failed on machines without qpdf. Tavotto now asks for a pikepdf version that ships a ready-made Intel Mac package. Other platforms are unchanged, and the desktop app was not affected.
