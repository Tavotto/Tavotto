"""Origin projects added to the public repository must not name the machine that saved them."""

import re
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures/origin"
# Third-party samples committed unchanged before this check. They carry their authors'
# own folder names (OriginLab's templates) or a placeholder (the figure gallery).
# Do not add to this list: regenerate a new sample from a temporary drive instead.
EARLIER = set(
    """
flights.opju
fmri.opju
iris.opju
originlab/2YsWaterfall3D.opju
originlab/2Ys_StackColLine.opju
originlab/2Ys_StackedCol.opju
originlab/2ZsXYZBars.opju
originlab/3DBar2Plane.opju
originlab/3DConLine.opju
originlab/3DCylinder.opju
originlab/3DHistogram.opju
originlab/3DMap.opju
originlab/3DXRD.opju
originlab/3DXRDBW.opju
originlab/3Dgradbars.opju
originlab/BarStick.opju
originlab/BarStyle.opju
originlab/BeAf2Ys.opju
originlab/BeAfBar.opju
originlab/BoxHist.opju
originlab/BoxNWidth.opju
originlab/BoxStyle.opju
originlab/CircularRadar.opju
originlab/Climate.opju
originlab/ColormapLine.opju
originlab/ColumnLine.opju
originlab/CornerHist-stored-counts.opju
originlab/CornerHist.opju
originlab/CorrChord.opju
originlab/CorrelationNetwork.opju
originlab/Delaunay.opju
originlab/DistBoxData.opju
originlab/DistributionArea.opju
originlab/EnergyDiagram.opju
originlab/ErrorRectangle.opju
originlab/GL3DFloatBar.opju
originlab/Gantt.opju
originlab/HeatmapGroup.opju
originlab/HeatmapGroup_Preview.opju
originlab/HeatmapLabel.opju
originlab/HorBox.opju
originlab/IShape.opju
originlab/LogLog.opju
originlab/MatrixBubble.opju
originlab/MeanConnBox.opju
originlab/MeanRef.opju
originlab/Notch.opju
originlab/OffsetStackArea.opju
originlab/PStackedBarMap.opju
originlab/PeriodicTable.opju
originlab/PieCat.opju
originlab/PolarHeatmap.opju
originlab/PosNegBar.opju
originlab/RadialBub.opju
originlab/RaisedReliefMap.opju
originlab/RngLabelsHisto.opju
originlab/ScaSmoLines.opju
originlab/Schoeller.opju
originlab/Speedometer.opju
originlab/StackedBarMap.opju
originlab/StackedColMultiP.opju
originlab/TerDensity.opju
originlab/Ternary0at1node.opju
originlab/TimeSeriesExplorer.opju
originlab/TriContourNoLine.opju
originlab/Tripartite.opju
originlab/VarHist.opju
originlab/ViolinSplitConf.opju
originlab/WaferMap.opju
originlab/WindVectorStick.opju
originlab/XOffsetSym.opju
originlab/XPSArea.opju
originlab/XXXYPlanels.opju
originlab/XXXYPlots.opju
originlab/YSharedDoubleX.opju
originlab/arrow.opju
originlab/clusterellipse.opju
originlab/clusterscatters.opju
originlab/csunburst.opju
originlab/ellipse.opju
originlab/g3DStackedBar.opju
originlab/gLine.opju
originlab/gLineSymbol.opju
originlab/gStackedCol.opju
originlab/gStackedLines.opju
originlab/gcirbar.opju
originlab/glStackedLineSymb.opju
originlab/gpyramid.opju
originlab/gradSunburst.opju
originlab/gradbars.opju
originlab/multiBridge.opju
originlab/pColormapLine.opju
originlab/raincloud.opju
originlab/triHeatmap.opju
originlab/waterfallcolorfill.opju
originlab/waterfallinset.opju
originlab/xrdpdf.opju
penguins_box.opju
penguins_density.opju
tips.opju
""".split()
)
# A drive path, a user folder, a Windows default machine name or a serial number.
PRIVATE = re.compile(
    r"(?<![a-zA-Z0-9])[a-zA-Z]:[\\/]|(?i:users[\\/]|desktop-[0-9a-z]{5}|serial|licen[sc]e)"
    r"|\b[0-9A-F]{4}(?:-[0-9A-F]{4}){2,}\b"
)


def test_new_origin_samples_carry_no_local_identity():
    found = {}
    checked = 0
    for path in sorted(FIXTURES.rglob("*")):
        name = path.relative_to(FIXTURES).as_posix()
        if path.suffix.lower() not in (".opj", ".opju", ".ogg", ".ogw", ".otp", ".otpu"):
            continue
        if name in EARLIER:
            continue
        checked += 1
        data = path.read_bytes()
        texts = [data.decode("latin-1")]
        texts += [data[start:].decode("utf-16le", "replace") for start in (0, 1)]
        if hits := sorted({m[0] for text in texts for m in PRIVATE.finditer(text)}):
            found[name] = hits
    assert checked and not found, found
