## The "building" badge on a canvas figure no longer stays up after the figure has been drawn

The "Building for the first time…" badge on a canvas figure was cleared only by a progress message from the engine. When that message was delayed or lost (an event stream buffered by a proxy or security software, a dropped connection), the figure had already been drawn but the badge stayed. The badge is now also cleared when the render response arrives, as long as no other version of that figure is still being drawn.
