## Changing many figures at once no longer fails with a false "interrupted" error

On a canvas with more figures than Tavotto keeps open at once, redrawing them all together could leave some figures with a message saying drawing was interrupted, probably for lack of memory. Nothing had run out of memory: Tavotto was still closing the previous drawing sessions. It now waits for those to finish, and every figure is drawn.
