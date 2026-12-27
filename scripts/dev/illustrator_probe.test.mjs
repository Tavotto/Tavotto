// ExtendScript 文件的输入、JSON 和只读契约。Adobe 自己的导入行为仍需 Illustrator 真机验收。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(
  new URL("./illustrator_probe.jsx", import.meta.url),
  "utf8",
);

function evaluate(args, build) {
  const calls = [];
  const layer = { name: "图稿", pageItems: [], layers: [] };
  const app = {
    documents: [],
    userInteractionLevel: "show",
    open(file) {
      assert.equal(this.userInteractionLevel, "hide");
      calls.push(["open", file.fsName]);
      return doc;
    },
  };
  const doc = {
    layers: [layer],
    gradients: [],
    nonNativeItems: [],
    close(option) {
      calls.push(["close", option]);
    },
  };
  build?.({ app, doc, layer });
  const raw = runInNewContext(source, {
    arguments: args,
    app,
    File: function File(name) {
      this.fsName = name;
    },
    UserInteractionLevel: { DONTDISPLAYALERTS: "hide" },
    SaveOptions: { DONOTSAVECHANGES: "discard" },
    PointType: { SMOOTH: 1, CORNER: 2 },
    FontBaselineOption: { NORMALBASELINE: 0 },
  });
  assert.equal(app.userInteractionLevel, "show");
  return { report: JSON.parse(raw), calls };
}

const point = (x, y) => ({
  anchor: [x, y],
  leftDirection: [x - 1, y],
  rightDirection: [x + 2, y],
  pointType: 1,
});
const curve = (parent, closed = false) => ({
  parent,
  typename: "PathItem",
  name: "膜",
  closed,
  filled: false,
  stroked: true,
  strokeWidth: 1.25,
  pathPoints: [point(1, 2), point(3, 4), { ...point(5, 6), pointType: 2 }],
});

test("compact report retains the public count and distinguishes each closed contour", () => {
  const { report, calls } = evaluate(["case.svg"], ({ layer }) => {
    const group = {
      parent: layer,
      typename: "GroupItem",
      name: '孔 "A"\\体',
      pageItems: [],
    };
    const compound = {
      parent: group,
      typename: "CompoundPathItem",
      pathItems: [],
      name: "壳",
    };
    compound.pathItems = [curve(compound, true), curve(compound, true)];
    group.pageItems = [compound, curve(group)];
    layer.pageItems = [group, compound, ...compound.pathItems];
  });
  assert.deepEqual(calls, [
    ["open", "case.svg"],
    ["close", "discard"],
  ]);
  assert.equal(report.layers[0].items.length, 1);
  const group = report.layers[0].items[0];
  assert.equal(group.name, '孔 "A"\\体');
  const [a, b] = group.children;
  assert.equal(a.points, -1);
  assert.equal(a.anchorCount, 6);
  assert.deepEqual(a.contours, [
    { closed: true, count: 3 },
    { closed: true, count: 3 },
  ]);
  assert.equal(b.points, 3);
  assert.equal(b.strokeWidth, 1.25);
  assert.deepEqual(b.contours, [{ closed: false, count: 3 }]);
});

test("opt-in coordinates include anchors and both controls in points", () => {
  const { report } = evaluate(["picture.svg", "anchors"], ({ layer }) => {
    layer.pageItems.push(curve(layer));
  });
  assert.equal(report.units, "pt");
  const [path] = report.layers[0].items;
  assert.deepEqual(path.contours[0].anchors[0], {
    anchor: [1, 2],
    left: [0, 2],
    right: [3, 2],
    smooth: true,
  });
  assert.equal(path.contours[0].anchors[2].smooth, false);
});

test("records sublayers, editable shifted text and unsupported art without double counting", () => {
  const { report } = evaluate(["sub.svg"], ({ layer }) => {
    const inner = { name: "内部", layers: [], pageItems: [] };
    const text = {
      typename: "TextFrame",
      parent: inner,
      contents: "H2O",
      name: "label",
      textRanges: [
        {
          characterAttributes: {
            textFont: { name: "ArialMT" },
            baselinePosition: 1,
          },
        },
      ],
    };
    inner.pageItems.push(text, { typename: "RasterItem", parent: inner });
    layer.pageItems.push(text);
    layer.layers.push(inner);
  });
  assert.equal(report.layers[0].items.length, 0);
  const [label, bitmap] = report.layers[0].sublayers[0].items;
  assert.deepEqual(label.fonts, ["ArialMT"]);
  assert.equal(label.shifted_runs, 1);
  assert.equal(bitmap.warning, "non-editable");
});

test("missing input and already open documents are untouched, including an alias", () => {
  assert.deepEqual(evaluate([]).calls, []);
  const same = evaluate(["case.svg"], ({ app }) => {
    app.documents.push({ fullName: { fsName: "case.svg" } });
  });
  assert.match(same.report.error, /already open/);
  assert.deepEqual(same.calls, []);
  const alias = evaluate(["other.svg"], ({ app, doc }) => {
    app.documents.push(doc);
  });
  assert.match(alias.report.error, /already open/);
  assert.deepEqual(alias.calls, [["open", "other.svg"]]);
});

test("failures during inspection and closing restore interaction and return diagnostics", () => {
  const broken = evaluate(["drawing.svg"], ({ doc }) => {
    Object.defineProperty(doc, "layers", {
      get() {
        throw Error("bad layers");
      },
    });
  });
  assert.match(broken.report.error, /bad layers/);
  assert.deepEqual(broken.calls.at(-1), ["close", "discard"]);
  const stuck = evaluate(["drawing.svg"], ({ doc }) => {
    doc.close = () => {
      throw Error("close failed");
    };
  });
  assert.match(stuck.report.error, /close failed/);
});

test("a bad path is reported; no partial JSON or invented anchor is emitted", () => {
  const { report } = evaluate(["case.svg", "anchors"], ({ layer }) => {
    const path = curve(layer);
    path.pathPoints[0].anchor[0] = NaN;
    layer.pageItems.push(path, curve(layer));
  });
  const [a, b] = report.layers[0].items;
  assert.match(a.warning, /unreadable/);
  assert.equal(a.contours, undefined);
  assert.equal(b.anchorCount, 3);
});
