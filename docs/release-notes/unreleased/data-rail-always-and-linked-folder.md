## Data is always in the left sidebar, and a project can connect a data folder

The Data entry in the left sidebar no longer disappears when a project has no data files, for example a project opened from a script. Open it and choose "Connect data folder" to attach a folder of data to the current project, without switching projects. The files in that folder are then listed in the sidebar and can be used to draw figures. The connected folder is only ever read, never written to, and it can be replaced or disconnected from the "..." menu at the top of the Data page. If the folder later moves or becomes unavailable, the page offers "Reconnect".

Two things to know. The path of the connected folder is kept in the project's own `tavottofile/` folder and is not included in project packages, diagnostic packs or shared reviews. And "Let AI prepare data" does not yet work on files inside a connected folder; the page says so and suggests copying the file into the project folder first.
