## Scripts with large embedded data can be run again

A script that carries its data inside the file (for example a table stored as one long base64 string) and is larger than 512 KB could not be run: the dependency check reported it as blocked and offered no next step, even though every package was installed. Such scripts now run normally.
