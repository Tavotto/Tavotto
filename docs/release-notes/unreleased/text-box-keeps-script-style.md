## Text boxes keep the script's own box style when you change the padding

If your script draws a text box with its own box style (for example a custom style that centres the text, or an arrow-shaped box), changing the box's padding in the inspector now keeps that style and only changes the padding. Turning rounded corners off and on again also brings the original style back. Previously, either change replaced the box with a plain rounded or square one. Edited scripts exported from Tavotto behave the same way.
