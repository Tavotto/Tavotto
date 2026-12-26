// Illustrator 只读探针（ADR 0208 §七之三）：打开一个 SVG → 读组树 / 名字 / 剪切组 / 文字与字体 / 渐变 → 不保存关闭。
// 用法：osascript -e 'tell application "Adobe Illustrator" to do javascript file "<本文件>" with arguments {"<svg 绝对路径>"}'
// 第二个参数可选 "anchors"，按轮廓列出锚点与左右手柄，坐标采用 Illustrator 文档的 pt。
// 不发按键、不保存文件。已经打开的文档不读、不关。返回一段 JSON 文本。
(function (args) {
  var path = args && args.length ? args[0] : null;
  if (!path) return '{"error":"no path"}';
  var details = args.length > 1 && args[1] === "anchors";
  var prev = app.userInteractionLevel;
  var doc = null, opened = [], result;
  function esc(s) {
    s = String(s);
    var out = "";
    for (var i = 0; i < s.length; i++) {
      var c = s.charAt(i), k = s.charCodeAt(i);
      if (c === '"' || c === "\\") out += "\\" + c;
      else if (k < 32) out += " ";
      else out += c;
    }
    return '"' + out + '"';
  }
  function failure(message) {
    return '{"error":' + esc(message) + "}";
  }
  function pair(xy) {
    if (!xy || !isFinite(xy[0]) || !isFinite(xy[1])) throw Error("bad coordinate");
    return "[" + Number(xy[0]) + "," + Number(xy[1]) + "]";
  }
  function contour(path) {
    var points = path.pathPoints;
    var part = '{"closed":' + Boolean(path.closed) + ',"count":' + points.length;
    if (details) {
      var coords = [];
      for (var i = 0; i < points.length; i++) {
        var p = points[i];
        coords.push('{"anchor":' + pair(p.anchor) + ',"left":' + pair(p.leftDirection) +
          ',"right":' + pair(p.rightDirection) + ',"smooth":' + (p.pointType === PointType.SMOOTH) + "}");
      }
      part += ',"anchors":[' + coords.join(",") + "]";
    }
    return part + "}";
  }
  function paths(it) {
    var single = it.typename === "PathItem";
    var parts = single ? [it] : it.pathItems;
    var contours = [], total = 0;
    for (var i = 0; i < parts.length; i++) {
      contours.push(contour(parts[i]));
      total += parts[i].pathPoints.length;
    }
    var p = parts[0];
    if (!p || (p.stroked && !isFinite(p.strokeWidth))) throw Error("bad path");
    // 留住旧字段 points 的约定，复合路径仍为 -1。真实总数一律读 anchorCount。
    return ',"filled":' + Boolean(p.filled) + ',"fill":' + esc(p.filled ? p.fillColor.typename : "none") +
      ',"stroked":' + Boolean(p.stroked) + ',"strokeWidth":' + (p.stroked ? Number(p.strokeWidth) : 0) +
      ',"points":' + (single ? total : -1) + ',"anchorCount":' + total + ',"contours":[' + contours.join(",") + "]";
  }
  function children(owner) {
    var items = [], source = owner.pageItems;
    for (var i = 0; i < source.length; i++) {
      if (source[i].parent === owner) items.push(walk(source[i]));
    }
    return "[" + items.join(",") + "]";
  }
  function walk(it) {
    var o = '{"type":' + esc(it.typename) + ',"name":' + esc(it.name || "");
    if (it.typename === "GroupItem") {
      o += ',"clipped":' + (it.clipped ? "true" : "false");
      o += ',"children":' + children(it);
    } else if (it.typename === "TextFrame") {
      var fonts = {};
      var runs = it.textRanges;
      var sup = 0;
      for (var r = 0; r < runs.length; r++) {
        try { fonts[runs[r].characterAttributes.textFont.name] = 1; } catch (e) {}
        try { if (runs[r].characterAttributes.baselinePosition !== FontBaselineOption.NORMALBASELINE) sup++; } catch (e2) {}
      }
      var fl = [];
      for (var f in fonts) fl.push(esc(f));
      o += ',"contents":' + esc(it.contents) + ',"fonts":[' + fl.join(",") + '],"shifted_runs":' + sup;
    } else if (it.typename === "PathItem" || it.typename === "CompoundPathItem") {
      try { o += paths(it); } catch (bad) { o += ',"warning":"unreadable path"'; }
    } else if (it.typename === "NonNativeItem" || it.typename === "PlacedItem" || it.typename === "RasterItem") {
      o += ',"warning":"non-editable"';
    }
    return o + "}";
  }
  function layers(list) {
    var out = [];
    for (var l = 0; l < list.length; l++) {
      var layer = list[l];
      var info = '{"name":' + esc(layer.name) + ',"items":' + children(layer);
      if (layer.layers.length) info += ',"sublayers":' + layers(layer.layers);
      out.push(info + "}");
    }
    return "[" + out.join(",") + "]";
  }
  function read() {
    var target = new File(path);
    var i;
    for (i = 0; i < app.documents.length; i++) {
      var other = app.documents[i];
      opened.push(other);
      try {
        if (other.fullName.fsName.toLowerCase() === target.fsName.toLowerCase()) {
          return failure("already open");
        }
      } catch (noName) {} // 未存盘的文档没有 fullName，仍按对象身份保护。
    }
    var loaded = app.open(target);
    for (i = 0; i < opened.length; i++) {
      if (loaded === opened[i]) return failure("already open");
    }
    doc = loaded;
    return '{"units":"pt","layers":' + layers(doc.layers) + ',"gradients":' + doc.gradients.length +
      ',"nonNative":' + doc.nonNativeItems.length + "}";
  }
  try {
    app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;
    result = read();
  } catch (err) {
    result = failure(err);
  } finally {
    try {
      if (doc) doc.close(SaveOptions.DONOTSAVECHANGES);
    } catch (cannotClose) {
      result = failure(cannotClose);
    } finally {
      app.userInteractionLevel = prev;
    }
  }
  return result;
})(arguments);
