## Recomputing a chart from data reads its axes for you

When you open "Recompute this chart from data" on a matplotlib SVG, Tavotto now reads the plot area and the tick values at both ends of each axis from the original figure and fills them in, so the recomputed line lands on the original axes without opening "More settings". It works whether the SVG keeps its text or has it converted to outlines. If an axis can't be read reliably (category labels, an offset such as "1e6", several subplots), that axis is left for you to fill in as before.
