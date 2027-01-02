function [marks, texts, series, minorMarks] = tavotto_recipe_marks(ax, view, bag)
%TAVOTTO_RECIPE_MARKS  坐标区子对象 → marks（绘制顺序）。未运行过。
%   series(k).handle / .marks：这个图形对象产出的 marks 下标，图例按它绑定。
marks = {};
texts = {};
series = struct('handle', {}, 'marks', {});
own = [ax.Title, ax.XLabel, ax.YLabel, ax.ZLabel];
if isprop(ax, 'Subtitle'), own = [own, ax.Subtitle]; end
kids = flipud(allchild(ax));   % 子对象新的在前；反过来就是绘制顺序（待实测，含隐藏对象的位置）
if ~isempty(view.pair), kids = onSide(ax, kids, view.pair, bag); end

bars = gobjects(0);
for k = 1:numel(kids)
    if isa(kids(k), 'matlab.graphics.chart.primitive.Bar'), bars(end + 1) = kids(k); end %#ok<AGROW>
end
baselineDone = false;
% xline / yline 默认画在全部数据之上（Layer='top'），排到最后
constant = arrayfun(@(h) isa(h, 'matlab.graphics.chart.decoration.ConstantLine'), kids);
kids = [kids(~constant); kids(constant)];

for k = 1:numel(kids)
    h = kids(k);
    if any(h == own), continue, end
    if ~strcmp(h.Visible, 'on'), continue, end
    if isa(h, 'matlab.graphics.chart.decoration.Baseline'), continue, end   % 跟着柱一起写
    first = numel(marks) + 1;
    id = sprintf('m%d-p1', k);
    known = bag.Count;
    try
        switch class(h)
            case {'matlab.graphics.chart.primitive.Line', 'matlab.graphics.primitive.Line'}
                made = lineMark(ax, h, view, bag, id);
            case 'matlab.graphics.chart.primitive.ErrorBar'
                made = errorbarMarks(ax, h, view, bag, id);
            case 'matlab.graphics.chart.primitive.Scatter'
                made = scatterMark(ax, h, view, bag, id);
            case 'matlab.graphics.chart.primitive.Bar'
                made = barMark(h, bars, view, bag, id);
                if ~baselineDone && strcmp(h.ShowBaseLine, 'on')
                    made{end + 1} = baselineMark(h, id); %#ok<AGROW>
                    baselineDone = true;
                end
            case 'matlab.graphics.chart.primitive.Stair'
                made = stairMark(ax, h, view, bag, id);
            case 'matlab.graphics.chart.primitive.Stem'
                made = stemMarks(ax, h, view, bag, id);
                if ~baselineDone && strcmp(h.ShowBaseLine, 'on') && ~isempty(made)
                    made = [{baselineMark(h, id)}, made]; %#ok<AGROW>
                    baselineDone = true;
                end
            case 'matlab.graphics.chart.primitive.Histogram'
                made = histogramMark(ax, h, view, bag, id);
            case 'matlab.graphics.chart.primitive.BoxChart'
                made = boxMark(h, view, bag, id);
            case 'matlab.graphics.primitive.Text'
                if isa(ax.XAxis, 'matlab.graphics.axis.decorator.CategoricalRuler') || isa(ax.YAxis, 'matlab.graphics.axis.decorator.CategoricalRuler')
                    tavotto_rx.refuse(bag, 'text on categorical axis'); made = {};
                else
                    made = textMark(h, view, bag, id);
                end
            case 'matlab.graphics.primitive.Image'
                made = imageMark(ax, h, view, bag, id);
            case {'matlab.graphics.primitive.Surface', 'matlab.graphics.chart.primitive.Surface'}
                made = cellMark(ax, h, view, bag, id);
            case 'matlab.graphics.chart.primitive.Contour'
                made = contourMark(ax, h, view, bag, id);
            case 'matlab.graphics.primitive.Patch'
                made = patchMarks(h, bag, id);
            case 'matlab.graphics.chart.primitive.Area'
                made = areaMark(h, kids(1:k - 1), kids, view, bag, id);
                if ~baselineDone && strcmp(h.ShowBaseLine, 'on') && ~isempty(made)
                    made = [{baselineMark(h, id)}, made]; %#ok<AGROW>
                    baselineDone = true;
                end
            case 'matlab.graphics.chart.decoration.ConstantLine'
                made = constantMark(ax, h, view, bag, id);
            otherwise
                tavotto_rx.refuse(bag, 'graphics object', class(h));
                made = {};
        end
    catch err
        tavotto_rx.refuse(bag, class(h), err.message);
        made = {};
    end
    % 看得见的对象没产出任何图元、又没给出拒绝理由：不许悄悄少画
    if isempty(made) && bag.Count == known && ~(isa(h, 'matlab.graphics.primitive.Text') && isempty(h.String))
        tavotto_rx.refuse(bag, 'object produced nothing', class(h));
    end
    for i = 1:numel(made)   % 存回时按 allchild 里的次序与类型认它
        made{i}.source = struct('child', find(allchild(ax) == h), 'type', regexprep(class(h), '.*\.', ''));
    end
    marks = [marks, made]; %#ok<AGROW>
    if ~isempty(made)
        series(end + 1) = struct('handle', h, 'marks', first:numel(marks)); %#ok<AGROW>
    end
end
minorMarks = minorTicks(ax, view);
end

% ---- 公共 -------------------------------------------------------------

function m = newMark(id, kind)
m = struct('id', id, 'kind', kind, 'panel', 'p1', 'label', NaN, 'keys', struct());
% 坐标范围之外的数据照原样写进配方，画图时按当前范围裁（记号按圆心，R2025a 实测）
if any(strcmp(kind, {'line', 'points', 'bars', 'errorbars', 'rules', 'band', 'polygons'})), m.clip = 'center'; end
end

function v = onRuler(h, v, name)
% 分类、日期、时长换成坐标数（见 tavotto_rx.plain）
if isnumeric(v), return, end
ax = ancestor(h, 'axes');
ruler = ax.([name 'Axis']);
if isdatetime(v) || isduration(v) || iscategorical(v), v = tavotto_rx.plain(v, ruler(min(end, 1 + strcmp(ax.YAxisLocation, 'right')))); end
end

function v = numbers(bag, v, what)
if ~isnumeric(v)
    tavotto_rx.refuse(bag, 'data type', [what ' ' class(v)]);
    v = [];
end
v = double(v(:)');
if any(isinf(v)), tavotto_rx.refuse(bag, 'infinite value', what); end
end

function flat2d(h, bag)
if isprop(h, 'ZData') && ~isempty(h.ZData), tavotto_rx.refuse(bag, '3-D data'); end
end

function [name, factor] = markerName(bag, marker)
% factor：配方的外接直径 ÷ MarkerSize。R2025a 矢量导出实测：o 直径 = MarkerSize，
% x 笔画全长 = MarkerSize，方块边长 = 0.78 × MarkerSize；+ _ | 另按 1.5 pt 取整；点是直径
% MarkerSize / 3 的实心圆；菱形宽 = MarkerSize、高 1.33 倍；五角星外接圆直径 = MarkerSize
switch marker
    case 'o', name = 'o'; factor = 1;
    case '+', name = '+'; factor = 1;
    case 'x', name = 'x'; factor = 1;
    case {'s', 'square'}, name = 's'; factor = 0.78 * sqrt(2);
    case {'^', 'v', '<', '>', '_', '|'}, name = marker; factor = 1;   % 画法按实测定
    case {'d', 'diamond'}, name = 'D'; factor = 1;
    case {'p', 'pentagram'}, name = '*'; factor = 1;
    case {'h', 'hexagram'}, name = 'hexagram'; factor = 1;
    case '*', name = 'asterisk'; factor = 1;
    case '.', name = '.'; factor = 1 / 3;
    otherwise
        tavotto_rx.refuse(bag, 'marker', marker);
        name = 'o'; factor = 1;
end
end

function spec = markerSpec(bag, ax, h, lineColor)
[name, factor] = markerName(bag, h.Marker);
diameter = h.MarkerSize * factor;
if any(strcmp(name, {'+', '_', '|'})), diameter = round(h.MarkerSize / 1.5) * 1.5; end   % 实测按 1.5 pt 取整
face = h.MarkerFaceColor;
if ischar(face) && strcmp(face, 'auto'), face = ax.Color; end
edge = h.MarkerEdgeColor;
if ischar(edge) && strcmp(edge, 'auto'), edge = lineColor; end
if strcmp(name, '.')   % 点的面色缺省是 none，画出来却是填实的
    name = 'o';
    if ischar(face) && strcmp(face, 'none'), face = edge; end
end
spec = struct('marker', name, 'size', diameter, ...
    'face', tavotto_rx.color(face, 1), 'edge', tavotto_rx.color(edge, 1), 'edge_width', h.LineWidth);
end

function line = stroke(bag, h)
line = tavotto_rx.line(h.Color, h.LineWidth, h.LineStyle);
if isprop(h, 'LineJoin')
    switch h.LineJoin
        case 'round', line.join = 'round';
        case 'miter', line.join = 'miter';
        case 'chamfer', line.join = 'bevel';
        otherwise, tavotto_rx.refuse(bag, 'LineJoin', h.LineJoin);
    end
end
end

% ---- 各类对象 ---------------------------------------------------------

function made = imageMark(ax, h, view, bag, id)
% imagesc / 按色阶取色的 image：写成带数值的网格。第 1 行在 y 最小处（imagesc 靠反向的 y 轴把它放到顶上）
made = {};
data = h.CData;
if ~isnumeric(data) && ~islogical(data), tavotto_rx.refuse(bag, 'image data type', class(data)); return, end
if ~ismatrix(data) || isempty(data), tavotto_rx.refuse(bag, 'truecolor image'); return, end
if ~strcmp(h.CDataMapping, 'scaled'), tavotto_rx.refuse(bag, 'image CDataMapping', h.CDataMapping); return, end
if ~isequal(h.AlphaData, 1), tavotto_rx.refuse(bag, 'image AlphaData'); return, end
if isprop(h, 'Interpolation') && ~strcmp(h.Interpolation, 'nearest'), tavotto_rx.refuse(bag, 'image Interpolation', h.Interpolation); return, end
if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'image on log axis'); return, end
data = double(data);
if any(~isfinite(data(:))), tavotto_rx.refuse(bag, 'image with NaN or Inf'); return, end
if size(ax.Colormap, 1) ~= 256, tavotto_rx.refuse(bag, 'colormap size', sprintf('%d', size(ax.Colormap, 1))); return, end
x = cellEdges(bag, onRuler(h, h.XData, 'X'), size(data, 2));
y = cellEdges(bag, onRuler(h, h.YData, 'Y'), size(data, 1));
if isempty(x) || isempty(y), return, end
m = newMark(id, 'grid');
m.x_edges = num2cell(x); m.y_edges = num2cell(y);
m.values = arrayfun(@(j) num2cell(data(j, :)), 1:size(data, 1), 'UniformOutput', false);
made = {onScale(m, ax)};
end

function made = cellMark(ax, h, view, bag, id)
% pcolor + shading flat：平放的网格，每格取左下角那个数；X、Y 是格子的边，末行末列不画
made = {};
data = h.CData;
if any(h.ZData(:) ~= 0), tavotto_rx.refuse(bag, '3-D data'); return, end
if ~isnumeric(data) || ~ismatrix(data) || any(size(data) < 2), tavotto_rx.refuse(bag, 'surface data'); return, end
if ~strcmp(h.FaceColor, 'flat') || ~strcmp(h.EdgeColor, 'none') || ~isequal(h.FaceAlpha, 1)
    tavotto_rx.refuse(bag, 'surface style'); return
end
if ~strcmp(h.CDataMapping, 'scaled'), tavotto_rx.refuse(bag, 'image CDataMapping', h.CDataMapping); return, end
if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'image on log axis'); return, end
if size(ax.Colormap, 1) ~= 256, tavotto_rx.refuse(bag, 'colormap size', sprintf('%d', size(ax.Colormap, 1))); return, end
x = samples(bag, onRuler(h, h.XData, 'X'), size(data, 2), 2);
y = samples(bag, onRuler(h, h.YData, 'Y'), size(data, 1), 1);
if isempty(x) || isempty(y), return, end
steps = {diff(x), diff(y)};
if any(cellfun(@(s) any(abs(s - s(1)) > 1e-9 * abs(s(1))), steps)), tavotto_rx.refuse(bag, 'uneven cells'); return, end
data = double(data(1:end - 1, 1:end - 1));
if any(~isfinite(data(:))), tavotto_rx.refuse(bag, 'image with NaN or Inf'); return, end
m = newMark(id, 'grid');
m.x_edges = num2cell(x); m.y_edges = num2cell(y);
m.values = arrayfun(@(j) num2cell(data(j, :)), 1:size(data, 1), 'UniformOutput', false);
made = {onScale(m, ax)};
end

function m = onScale(m, ax)
map = ax.Colormap;
m.cmap = arrayfun(@(k) {(k - 1) / 255, tavotto_rx.color(map(k, :), 1)}, 1:256, 'UniformOutput', false);
m.limits = ax.CLim;
m.scale = 'c';
m.color_scale = ax.ColorScale;
end

function made = contourMark(ax, h, view, bag, id)
% contour / contourf：采样网格与切的高度；颜色按坐标区的色阶取
made = {};
data = h.ZData;
if ~isnumeric(data) || any(~isfinite(data(:))), tavotto_rx.refuse(bag, 'contour data'); return, end
if h.FaceAlpha ~= 1 || h.EdgeAlpha ~= 1, tavotto_rx.refuse(bag, 'contour transparency'); return, end
if ~isequal(h.ZLocation, 0), tavotto_rx.refuse(bag, 'contour ZLocation'); return, end
if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'contour on log axis'); return, end
if size(ax.Colormap, 1) ~= 256, tavotto_rx.refuse(bag, 'colormap size', sprintf('%d', size(ax.Colormap, 1))); return, end
x = samples(bag, onRuler(h, h.XData, 'X'), size(data, 2), 2);
y = samples(bag, onRuler(h, h.YData, 'Y'), size(data, 1), 1);
if isempty(x) || isempty(y), return, end
filled = ~strcmp(h.FaceColor, 'none');
if filled && ~strcmp(h.FaceColor, 'flat'), tavotto_rx.refuse(bag, 'contour FaceColor'); return, end
lined = ~strcmp(h.LineStyle, 'none') && ~strcmp(h.EdgeColor, 'none');
m = newMark(id, 'contours');
m.x = num2cell(x); m.y = num2cell(y);
m.values = arrayfun(@(j) num2cell(double(data(j, :))), 1:size(data, 1), 'UniformOutput', false);
m.levels = num2cell(double(h.LevelList(:)'));
m.filled = filled;
m.line = NaN;
if lined
    m.line = struct('width', h.LineWidth, 'color', 'flat', 'dash', NaN);
    if ~strcmp(h.LineStyle, '-'), m.line.dash = tavotto_rx.dash(h.LineStyle, h.LineWidth); end
    if ~strcmp(h.EdgeColor, 'flat'), m.line.color = tavotto_rx.color(h.EdgeColor, 1); end
end
m = contourLabels(m, ax, h, bag, lined);
made = {onScale(m, ax)};
end

function m = contourLabels(m, ax, h, bag, lined)
% 写在线上的数值：位置、角度由 MATLAB 排好；线在文字处断开，断口从断开后的线段端点读
if strcmp(h.ShowText, 'off'), return, end
if ~lined, tavotto_rx.refuse(bag, 'contour labels without lines'); return, end
laid = tavotto_rx.kept(h, 'labels');
if isempty(laid), laid = tavotto_rx.labels(h); end
prims = laid.texts;
if isempty(prims), return, end
levels = double(h.LevelList(:)');
[gx, gy] = meshgrid(cell2mat(m.x), cell2mat(m.y));
if isa(h.LabelFormat, 'function_handle')
    named = arrayfun(@(v) char(string(h.LabelFormat(v))), levels, 'UniformOutput', false);
else
    named = arrayfun(@(v) sprintf(char(h.LabelFormat), v), levels, 'UniformOutput', false);
end
items = cell(1, numel(prims));
for k = 1:numel(prims)
    t = prims{k};
    at = t.at;
    font = t.font;
    if numel(at) ~= 3 || ~t.centred || t.boxed
        tavotto_rx.refuse(bag, 'contour label layout'); return
    end
    if ~strcmp(font.Name, ax.FontName) || ~strcmp(font.Weight, prims{1}.font.Weight) || ~strcmp(font.Angle, 'normal') || font.Size ~= prims{1}.font.Size
        tavotto_rx.refuse(bag, 'contour label font'); return
    end
    str = t.text;
    if isempty(str) || size(str, 1) ~= 1 || (~strcmp(t.interpreter, 'none') && any(ismember(str, '\^_{}$')))
        tavotto_rx.refuse(bag, 'contour label text'); return
    end
    % 弯处的文字离线有一段，按那里的高度会认到邻近的一条：先看写的是哪条的数值
    off = abs(levels - interp2(gx, gy, double(h.ZData), at(1), at(2)));
    off(~strcmp(strtrim(named), strtrim(str))) = Inf;
    [least, level] = min(off);
    if ~isfinite(least), tavotto_rx.refuse(bag, 'contour label text', str); return, end
    items{k} = struct('level', level - 1, 'x', at(1), 'y', at(2), 'angle', mod(t.rotation + 180, 360) - 180, 'text', str);
end
m.labels = struct('bold', strcmp(prims{1}.font.Weight, 'bold'), 'size', prims{1}.font.Size, 'color', 'flat', 'items', {items}, 'ends', {laid.ends});
if ~strcmp(h.LabelColor, 'flat'), m.labels.color = tavotto_rx.color(h.LabelColor, 1); end
end

function at = samples(bag, at, count, dim)
% XData / YData 可以是向量，也可以是 meshgrid 出来的矩阵
at = double(at);
if ~isvector(at)
    if dim == 2, line = at(1, :); else, line = at(:, 1)'; end
    if dim == 2, same = isequal(at, repmat(line, size(at, 1), 1)); else, same = isequal(at, repmat(line', 1, size(at, 2))); end
    if ~same, tavotto_rx.refuse(bag, 'contour on a curved grid'); at = []; return, end
    at = line;
end
at = at(:)';
if numel(at) ~= count || any(~isfinite(at)) || any(diff(at) <= 0), tavotto_rx.refuse(bag, 'contour samples'); at = []; end
end

function edges = cellEdges(bag, at, count)
% XData / YData 给的是首末格的中心
edges = [];
at = double(at);
if isempty(at), tavotto_rx.refuse(bag, 'image extent'); return, end
if count == 1
    step = 1;
    if at(end) ~= at(1), step = at(end) - at(1); end
else
    step = (at(end) - at(1)) / (count - 1);
end
if ~(step > 0), tavotto_rx.refuse(bag, 'image with descending XData or YData'); return, end
edges = at(1) - step / 2 + step * (0:count);
end

function made = patchMarks(h, bag, id)
% fill / patch：逐个面一个多边形
made = {};
face = h.FaceColor;
edge = h.EdgeColor;
if ischar(face) && ~strcmp(face, 'none'), tavotto_rx.refuse(bag, 'patch face color', face); return, end
if ischar(edge) && ~strcmp(edge, 'none'), tavotto_rx.refuse(bag, 'patch edge color', edge); return, end
if ischar(h.FaceAlpha) || ischar(h.EdgeAlpha), tavotto_rx.refuse(bag, 'patch vertex alpha'); return, end
if ~strcmp(h.Marker, 'none'), tavotto_rx.refuse(bag, 'patch marker', h.Marker); return, end
v = double(h.Vertices);
if size(v, 2) > 2 && any(v(:, 3) ~= 0), tavotto_rx.refuse(bag, '3-D data'); return, end
if strcmp(h.LineStyle, 'none'), edge = 'none'; end
line = NaN;
if ~ischar(edge)
    line = tavotto_rx.line(edge, h.LineWidth, h.LineStyle);
    line.color = tavotto_rx.color(edge, h.EdgeAlpha);
    switch h.LineJoin
        case 'miter', line.join = 'miter';
        case 'round', line.join = 'round';
        otherwise, line.join = 'bevel';
    end
end
faces = h.Faces;
for f = 1:size(faces, 1)
    at = faces(f, ~isnan(faces(f, :)));
    ring = v(at, 1:2);
    if size(ring, 1) < 3 || any(~isfinite(ring(:))), tavotto_rx.refuse(bag, 'patch with gaps'); return, end
    % 自身叠两层以上的环（如五角星）：填充规则两边未必一致
    if windsTwice(ring), tavotto_rx.refuse(bag, 'self-overlapping patch'); return, end
    m = newMark(sprintf('%s-%d', id, f), 'polygons');
    m.rings = {num2cell(ring, 2)'};
    m.face = tavotto_rx.color(face, h.FaceAlpha);
    m.line = line;
    made{end + 1} = m; %#ok<AGROW>
end
end

function yes = windsTwice(ring)
lo = min(ring, [], 1);
span = max(ring, [], 1) - lo;
span(span == 0) = 1;
p = (ring - lo) ./ span;
q = p([2:end 1], :);
[gx, gy] = meshgrid((1:60) / 61 + 1e-4, (1:60) / 61 + 2e-4);
total = zeros(size(gx));
for k = 1:size(p, 1)
    side = (q(k, 1) - p(k, 1)) * (gy - p(k, 2)) - (gx - p(k, 1)) * (q(k, 2) - p(k, 2));
    total = total + (p(k, 2) <= gy & q(k, 2) > gy & side > 0) - (p(k, 2) > gy & q(k, 2) <= gy & side < 0);
end
yes = any(abs(total(:)) > 1);
end

function made = areaMark(h, before, kids, view, bag, id)
tavotto_rx.internal(bag);
% area：只描顶边；同一次调用画出的几层按 AreaPeerID 逐层累加
made = {};
if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'area on log axis'); return, end
if isprop(h, 'Horizontal') && strcmp(h.Horizontal, 'on'), tavotto_rx.refuse(bag, 'horizontal area'); return, end
x = numbers(bag, onRuler(h, h.XData, 'X'), 'XData');
y = numbers(bag, h.YData, 'YData');
if numel(x) ~= numel(y) || numel(x) < 2 || any(isnan([x y])), tavotto_rx.refuse(bag, 'area data'); return, end
low = repmat(h.BaseValue, size(x));
below = zeros(size(x));
stacked = false;
for k = 1:numel(kids)
    o = kids(k);
    if o == h || ~isa(o, 'matlab.graphics.chart.primitive.Area') || o.AreaPeerID ~= h.AreaPeerID, continue, end
    stacked = true;
    if ~strcmp(o.Visible, 'on') || ~isequal(numbers(bag, onRuler(o, o.XData, 'X'), 'XData'), x), tavotto_rx.refuse(bag, 'uneven stacked area'); return, end
end
for k = 1:numel(before)
    o = before(k);
    if isa(o, 'matlab.graphics.chart.primitive.Area') && o.AreaPeerID == h.AreaPeerID
        below = below + double(o.YData(:)');
        low = below;
    end
end
face = h.FaceColor;
edge = h.EdgeColor;
if ischar(face) && ~strcmp(face, 'none'), tavotto_rx.refuse(bag, 'area face color', face); return, end
if ischar(edge) && ~strcmp(edge, 'none'), tavotto_rx.refuse(bag, 'area edge color', edge); return, end
if strcmp(h.LineStyle, 'none'), edge = 'none'; end
m = newMark(id, 'band');
m.x = num2cell(x);
m.low = num2cell(low);
m.high = num2cell(below + y);
m.orient = 'v';
m.face = tavotto_rx.color(face, h.FaceAlpha);
m.edge = NaN;
if ~ischar(edge)
    line = tavotto_rx.line(edge, h.LineWidth, h.LineStyle);
    line.color = tavotto_rx.color(edge, h.EdgeAlpha);
    line.join = 'round';
    line.cap = 'butt';
    m.edge = struct('high', line);
end
made = {m};
end

function made = constantMark(ax, h, view, bag, id)
made = {};
if isprop(h, 'Layer') && ~strcmp(h.Layer, 'top'), tavotto_rx.refuse(bag, 'constant line layer', h.Layer); return, end
if strcmp(ax.Layer, 'top'), tavotto_rx.refuse(bag, 'constant line on top-layer axes'); return, end
tavotto_rx.rulerOnTop(ax, bag);
if strcmp(h.LineStyle, 'none'), return, end
value = numbers(bag, onRuler(h, h.Value, upper(h.InterceptAxis)), 'Value');
if isempty(value) || any(isnan(value)), tavotto_rx.refuse(bag, 'constant line value'); return, end
m = newMark(id, 'rules');
if strcmp(h.InterceptAxis, 'x'), m.orient = 'v'; else, m.orient = 'h'; end
m.at = num2cell(value);
m.line = tavotto_rx.line(h.Color, h.LineWidth, h.LineStyle);
m.line.color = tavotto_rx.color(h.Color, h.Alpha);
m.line.cap = 'butt';
made = {m};
if ~isempty(char(strjoin(string(h.Label), '')))
    if numel(value) > 1, tavotto_rx.refuse(bag, 'labels on several constant lines'); return, end
    made = [made, constantLabel(h, value, view, bag, id)];
end
end

function made = constantLabel(h, value, view, bag, id)
% 参考线的文字：沿线离绘图框 2.5 pt；跨线方向是字体上伸 / 下伸外加约 0.8 pt 与四分之一线宽
% （R2025a 矢量导出实测，另有不到 0.5 pt 的像素取整，由读图端按导出页校准）
made = {};
upright = strcmp(h.InterceptAxis, 'x');
onLine = (upright && strcmp(h.LabelOrientation, 'aligned') && strcmp(h.LabelHorizontalAlignment, 'center')) || ...
    (~upright && strcmp(h.LabelVerticalAlignment, 'middle'));
if onLine, tavotto_rx.refuse(bag, 'constant line label on the line'); return, end   % 来源把线在文字处断开
% 线移到范围外后 MATLAB 不画线，文字照画（R2025a 实测），所以不按范围取舍
m = newMark([id '-label'], 'text');
m.size = h.FontSize;
m.color = tavotto_rx.color(h.LabelColor, 1);
m.weight = h.FontWeight;
m.style = h.FontAngle;
m.family = tavotto_rx.family(bag, h.FontName);
m = tavotto_rx.withText(m, bag, h.Label, h.Interpreter);
m.text = {m.text};
if isfield(m, 'math'), m.math = {m.math}; end
up = 0.905 * h.FontSize; down = 0.212 * h.FontSize;   % Arial 的上伸与下伸
gap = 0.8 + h.LineWidth / 4;
sides = struct('left', -1, 'center', 0, 'right', 1, 'bottom', -1, 'middle', 0, 'top', 1);
aligns = {'left', 'center', 'right'};
flat = sides.(h.LabelHorizontalAlignment);
tall = sides.(h.LabelVerticalAlignment);
% 贴着线的一侧：-1 基线在线的上 / 左方，1 在另一侧
rests = [down + gap, -(up - down) / 2, -(up + gap)];
if ~upright
    m.x = {along(view.x, flat)}; m.y = {value};
    m.ha = aligns{flat + 2}; m.rotation = 0;
    m.dx = -2.5 * flat; m.dy = rests(2 - tall);
elseif strcmp(h.LabelOrientation, 'aligned')
    m.x = {value}; m.y = {along(view.y, tall)};
    m.ha = aligns{tall + 2}; m.rotation = 90;
    m.dx = -rests(flat + 2); m.dy = -2.5 * tall;
else
    m.x = {value}; m.y = {along(view.y, tall)};
    m.ha = aligns{2 - flat}; m.rotation = 0;
    m.dx = flat * (2.5 + h.LineWidth / 4);
    m.dy = [down + 0.85, -(up - down) / 2, -(up + 1)] * [tall == -1; tall == 0; tall == 1];
end
m.va = 'baseline';
made = {m};
end

function v = along(ruler, side)
% 轴上的落点：-1 起端，0 正中，1 末端
v = ruler.limits;
if ruler.log, v = log10(v); end
v = v(1) + (side + 1) / 2 * (v(2) - v(1));
if ruler.log, v = 10 ^ v; end
end

function made = lineMark(ax, h, view, bag, id)
made = {};
flat2d(h, bag);
x = numbers(bag, onRuler(h, h.XData, 'X'), 'XData');
y = numbers(bag, onRuler(h, h.YData, 'Y'), 'YData');
if numel(x) ~= numel(y) || isempty(x), tavotto_rx.refuse(bag, 'empty or uneven line'); return, end
hasLine = ~strcmp(h.LineStyle, 'none');
hasMarker = ~strcmp(h.Marker, 'none');
if ~hasLine && ~hasMarker, return, end
% 只标部分点时 at 是下标，全标时为空
at = [];
if hasMarker && ~isequal(h.MarkerIndices(:)', 1:numel(x))
    at = double(h.MarkerIndices(:)');
    if any(at > numel(x)), tavotto_rx.refuse(bag, 'MarkerIndices out of range'); return, end
end
spec = [];
if hasMarker, spec = markerSpec(bag, ax, h, h.Color); end
if hasLine
    m = newMark(id, 'line');
    m.x = num2cell(x); m.y = num2cell(y);
    m.step = NaN;
    m.line = stroke(bag, h);
    if hasMarker, m.marker = spec; else, m.marker = NaN; end
    if hasMarker && ~isempty(at), m.marker_indices = num2cell(at - 1); end
    if hasMarker && isempty(h.MarkerIndices), m.marker = NaN; end   % 空列表 = 不画记号
else
    if isempty(h.MarkerIndices), return, end
    if ~isempty(at), x = x(at); y = y(at); end   % 只有记号：没点到的数据本来就不画
    m = newMark(id, 'points');
    m.x = num2cell(x); m.y = num2cell(y);
    for f = fieldnames(spec)'
        m.(f{1}) = spec.(f{1});
    end
end
made = {m};
end

function made = stairMark(ax, h, view, bag, id)
made = {};
x = numbers(bag, onRuler(h, h.XData, 'X'), 'XData');
y = numbers(bag, onRuler(h, h.YData, 'Y'), 'YData');
if numel(x) ~= numel(y) || isempty(x), tavotto_rx.refuse(bag, 'empty or uneven line'); return, end
% 断点处台阶怎么断没量过
if any(isnan(x)) || any(isnan(y)), tavotto_rx.refuse(bag, 'stairs with gaps'); return, end
if strcmp(h.LineStyle, 'none'), tavotto_rx.refuse(bag, 'stairs without line'); return, end
% 虚线台阶的相位没量过
if ~strcmp(h.LineStyle, '-'), tavotto_rx.refuse(bag, 'dashed stairs'); return, end
m = newMark(id, 'line');
m.x = num2cell(x); m.y = num2cell(y);
m.step = 'post';
m.line = stroke(bag, h);
m.marker = NaN;
if ~strcmp(h.Marker, 'none'), m.marker = markerSpec(bag, ax, h, h.Color); end
made = {m};
end

function made = stemMarks(ax, h, view, bag, id)
made = {};
flat2d(h, bag);
x = numbers(bag, onRuler(h, h.XData, 'X'), 'XData');
y = numbers(bag, onRuler(h, h.YData, 'Y'), 'YData');
if numel(x) ~= numel(y) || isempty(x) || any(isnan(x)) || any(isnan(y))
    tavotto_rx.refuse(bag, 'empty or uneven stem'); return
end
if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'stem on log axis'); return, end
if ~strcmp(h.LineStyle, '-'), tavotto_rx.refuse(bag, 'dashed stem', h.LineStyle); return, end
m = newMark([id '-s'], 'segments');
m.x0 = num2cell(x); m.x1 = num2cell(x);
m.y0 = num2cell(repmat(h.BaseValue, 1, numel(x))); m.y1 = num2cell(y);
m.arrow = NaN;
m.line = stroke(bag, h);
made = {m};
if ~strcmp(h.Marker, 'none')
    p = newMark([id '-m'], 'points');
    p.x = num2cell(x); p.y = num2cell(y);
    spec = markerSpec(bag, ax, h, h.Color);
    % stem 的 'auto' 填充是线的颜色（plot 的是坐标区底色）
    if ischar(h.MarkerFaceColor) && strcmp(h.MarkerFaceColor, 'auto'), spec.face = tavotto_rx.color(h.Color, 1); end
    for f = fieldnames(spec)'
        p.(f{1}) = spec.(f{1});
    end
    made{end + 1} = p;
end
end

function made = histogramMark(ax, h, view, bag, id)
made = {};
if view.x.log, tavotto_rx.refuse(bag, 'bars on log axis'); return, end
if ~strcmp(h.DisplayStyle, 'bar'), tavotto_rx.refuse(bag, 'histogram style', h.DisplayStyle); return, end
if ~strcmp(h.LineStyle, '-') && ~strcmp(h.LineStyle, 'none'), tavotto_rx.refuse(bag, 'dashed bar edge'); return, end
edges = numbers(bag, h.BinEdges, 'BinEdges');
top = numbers(bag, h.Values, 'Values');
widths = diff(edges);
if isempty(top) || numel(widths) ~= numel(top) || any(abs(widths - widths(1)) > 1e-9 * abs(widths(1)))
    tavotto_rx.refuse(bag, 'histogram with uneven bins'); return
end
face = h.FaceColor;
if ischar(face) && strcmp(face, 'auto')
    face = ax.ColorOrder(mod(h.SeriesIndex - 1, size(ax.ColorOrder, 1)) + 1, :);
end
if ~(ischar(face) && strcmp(face, 'none')) && ~isequal(size(face), [1 3])
    tavotto_rx.refuse(bag, 'bar face color'); return
end
edge = h.EdgeColor;
if ischar(edge) && ~strcmp(edge, 'none'), tavotto_rx.refuse(bag, 'bar edge color', edge); return, end
if strcmp(h.LineStyle, 'none'), edge = 'none'; end
m = newMark(id, 'bars');
m.pos = num2cell((edges(1:end - 1) + edges(2:end)) / 2);
m.width = widths(1);
m.top = num2cell(top);
if strcmp(h.Orientation, 'horizontal'), m.orient = 'h'; else, m.orient = 'v'; end
m.face = tavotto_rx.color(face, h.FaceAlpha);
m.edge = tavotto_rx.color(edge, h.EdgeAlpha);
m.edge_width = h.LineWidth;
m.base = num2cell(zeros(1, numel(top)));
made = {m};
end

function made = boxMark(h, view, bag, id)
% boxchart：只写位置、宽度与每组的原始观测；四分位数、须与离群点由画图一侧算
tavotto_rx.internal(bag);
made = {};
if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'box chart on log axis'); return, end
horizontal = strcmp(h.Orientation, 'horizontal');
across = 'X';
if horizontal, across = 'Y'; end
at = numbers(bag, onRuler(h, h.XData, across), 'XData');
y = numbers(bag, h.YData, 'YData');
if numel(at) ~= numel(y) && ~isvector(h.YData) && numel(at) == size(h.YData, 2)   % 矩阵：一列一个箱子
    at = repelem(at, size(h.YData, 1));
end
if isempty(y) || numel(at) ~= numel(y), tavotto_rx.refuse(bag, 'empty or uneven box chart'); return, end
keep = ~isnan(at) & ~isnan(y);
at = at(keep); y = y(keep);
pos = unique(at);
groups = arrayfun(@(p) num2cell(y(at == p)), pos, 'UniformOutput', false);
if isempty(groups) || any(cellfun(@numel, groups) < 2), tavotto_rx.refuse(bag, 'box with one observation'); return, end
% 分色并排：每色占 ColorGroupWidth / 色数（以位置间距计），箱宽与帽宽同比缩小（R2025a 矢量导出实测）
share = 1;
if h.NumColorGroups > 1 && strcmp(h.ColorGroupLayout, 'grouped')
    share = h.ColorGroupWidth / h.NumColorGroups;
    pos = pos + (h.PeerID - (h.NumColorGroups + 1) / 2) * share * h.XDataUnitWidth_I;
elseif h.ColorGroupWidth ~= 1 && strcmp(h.ColorGroupLayout, 'grouped')
    tavotto_rx.refuse(bag, 'box group width'); return
end
inks = {h.BoxFaceColor, h.BoxEdgeColor, h.BoxMedianLineColor, h.WhiskerLineColor};
if any(cellfun(@(c) ~isequal(size(c), [1 3]) && ~strcmp(c, 'none'), inks))
    tavotto_rx.refuse(bag, 'box color'); return
end
m = newMark(id, 'boxes');
m.pos = num2cell(pos);
m.values = groups;
m.width = h.BoxWidth * share;
m.cap_width = h.CapWidth * share;
m.notch = strcmp(h.Notch, 'on');
if horizontal, m.orient = 'h'; else, m.orient = 'v'; end
m.face = tavotto_rx.color(h.BoxFaceColor, h.BoxFaceAlpha);
m.edge = tavotto_rx.color(h.BoxEdgeColor, 1);
m.edge_width = h.LineWidth;
m.median = tavotto_rx.color(h.BoxMedianLineColor, 1);
m.whisker = tavotto_rx.line(h.WhiskerLineColor, h.LineWidth, h.WhiskerLineStyle);
m.marker = NaN;
if ~strcmp(h.MarkerStyle, 'none')
    if strcmp(h.JitterOutliers, 'on'), tavotto_rx.refuse(bag, 'jittered outliers'); end
    % 离群点的笔宽恒为 1 pt，不随 LineWidth（R2025a 矢量导出实测）
    look = struct('Marker', h.MarkerStyle, 'MarkerSize', h.MarkerSize, 'LineWidth', 1, ...
        'MarkerFaceColor', 'none', 'MarkerEdgeColor', h.MarkerColor);
    m.marker = markerSpec(bag, [], look, h.MarkerColor);
end
made = {m};
end

function made = errorbarMarks(ax, h, view, bag, id)
made = {};
flat2d(h, bag);
x = numbers(bag, onRuler(h, h.XData, 'X'), 'XData');
y = numbers(bag, onRuler(h, h.YData, 'Y'), 'YData');
if numel(x) ~= numel(y) || isempty(x), tavotto_rx.refuse(bag, 'empty or uneven errorbar'); return, end
% LineStyle 只管连线，须与帽恒为实线（R2025a 矢量导出实测）
whisker = tavotto_rx.line(h.Color, h.LineWidth, '-');
if ~strcmp(h.LineStyle, 'none'), line = stroke(bag, h); end
half = h.CapSize / 2;
directions = {'v', 'Y'; 'h', 'X'};
for d = 1:2
    U = directions{d, 2};
    if isprop(h, [U 'NegativeDelta'])
        minus = h.([U 'NegativeDelta']); plus = h.([U 'PositiveDelta']);
    elseif d == 1
        minus = h.LData; plus = h.UData;
    else
        minus = h.XLData; plus = h.XUData;
    end
    if isempty(minus) && isempty(plus), continue, end
    minus = numbers(bag, minus, 'error'); plus = numbers(bag, plus, 'error');
    % 整个系列只给一侧：须只伸向那一侧，帽只画在那一端
    capEnd = '';
    if isempty(plus), capEnd = 'low'; plus = zeros(size(minus)); plus(isnan(minus)) = NaN; end
    if isempty(minus), capEnd = 'high'; minus = zeros(size(plus)); minus(isnan(plus)) = NaN; end
    if numel(minus) ~= numel(x) || numel(plus) ~= numel(x)
        tavotto_rx.refuse(bag, 'one-sided error bar'); continue
    end
    if d == 1, pos = x; center = y; else, pos = y; center = x; end
    low = center - abs(minus); high = center + abs(plus);
    m = newMark(sprintf('%s-%s', id, directions{d, 1}), 'errorbars');
    m.pos = num2cell(pos); m.center = num2cell(center);
    m.low = num2cell(low); m.high = num2cell(high);
    m.orient = directions{d, 1};
    m.cap = half;
    if ~isempty(capEnd), m.cap_end = capEnd; end
    m.line = whisker;
    m.marker = NaN;
    made{end + 1} = m; %#ok<AGROW>
end
% 连线与记号另写一条曲线（两者同色同线宽）
hasLine = ~strcmp(h.LineStyle, 'none');
hasMarker = ~strcmp(h.Marker, 'none');
if hasMarker
    spec = markerSpec(bag, ax, h, h.Color);
end
if hasLine
    m = newMark([id '-l'], 'line');
    m.x = num2cell(x); m.y = num2cell(y);
    m.step = NaN;
    m.line = line;
    if hasMarker, m.marker = spec; else, m.marker = NaN; end
    made{end + 1} = m;
elseif hasMarker
    m = newMark([id '-l'], 'points');
    m.x = num2cell(x); m.y = num2cell(y);
    for f = fieldnames(spec)'
        m.(f{1}) = spec.(f{1});
    end
    made{end + 1} = m;
end
end

function [x, y] = jittered(h, x, y, view, bag)
% 抖动的散点：数据照记画出来的位置。位置只在标记图元的顶点里（数据坐标、单精度），同一份数据每次
% 都一样。没抖动的那一轴必须与数据相同，借此确认顶点与数据行一一对应。
moved = [false, false];
names = {'XJitter', 'YJitter'};
for k = 1:2, moved(k) = isprop(h, names{k}) && ~strcmp(h.(names{k}), 'none'); end
old = false;   % 旧写法 scatter(..., 'jitter', 'on')：不体现在 XJitter 上，只挪横坐标
try old = strcmp(get(h, 'Jitter'), 'on'); catch, end
if ~any(moved) && ~old, return, end
if ~any(moved), moved(1) = true; end
slack = 1e-6;
state = warning('off', 'MATLAB:structOnObject');
restore = onCleanup(@() warning(state));
try
    drawnow;
    inside = struct(h);
    at = double(inside.MarkerHandle.VertexData);
catch
    tavotto_rx.refuse(bag, 'jitter', 'positions'); return
end
data = {x, y};
if (view.x.log || view.y.log) && size(at, 1) >= 2   % 有对数轴时顶点按坐标范围归一到 0–1
    rulers = {view.x, view.y};
    for k = 1:2
        ends = rulers{k}.limits;
        if rulers{k}.log, at(k, :) = 10 .^ (log10(ends(1)) + at(k, :) * diff(log10(ends)));
        else, at(k, :) = ends(1) + at(k, :) * diff(ends); end
    end
    slack = 1e-5;
end
for k = 1:2
    if size(at, 2) ~= numel(x) || any(~isfinite(at(k, :))) || ...
            (~moved(k) && any(abs(at(k, :) - data{k}) > slack * max(1, abs(data{k}))))
        tavotto_rx.refuse(bag, 'jitter', 'rows'); return
    end
    if moved(k), data{k} = round(at(k, :), 7, 'significant'); end
end
x = data{1}; y = data{2};
end

function made = scatterMark(ax, h, view, bag, id)
made = {};
flat2d(h, bag);
x = numbers(bag, onRuler(h, h.XData, 'X'), 'XData');
y = numbers(bag, onRuler(h, h.YData, 'Y'), 'YData');
n = numel(x);
if n == 0 || numel(y) ~= n, tavotto_rx.refuse(bag, 'empty or uneven scatter'); return, end
[x, y] = jittered(h, x, y, view, bag);
if ~(isnumeric(h.MarkerFaceAlpha) && isnumeric(h.MarkerEdgeAlpha))
    tavotto_rx.refuse(bag, 'per-point alpha'); return
end
[name, factor] = markerName(bag, h.Marker);
if strcmp(name, '.'), tavotto_rx.refuse(bag, 'marker', 'dot scatter'); return, end   % 散点里的点未量过
area = double(h.SizeData(:)');
if numel(area) ~= 1 && numel(area) ~= n, tavotto_rx.refuse(bag, 'SizeData length'); return, end
sizes = sqrt(area) * factor;   % SizeData 是 pt²
values = double(h.CData(:)');
mapped = isequal(h.MarkerFaceColor, 'flat') && isequal(h.MarkerEdgeColor, 'none') && strcmp(name, 'o') && ...
    isvector(h.CData) && numel(values) == n && n ~= 3;   % 三个数时 MATLAB 也当成一个 RGB
if mapped   % 每点一个数值，按坐标区的色阶取色
    if size(ax.Colormap, 1) ~= 256, tavotto_rx.refuse(bag, 'colormap size', sprintf('%d', size(ax.Colormap, 1))); return, end
    if any(~isfinite(values)) || any(isnan(x)) || any(isnan(y)), tavotto_rx.refuse(bag, 'colormapped scatter', 'gaps'); return, end
    m = newMark(id, 'points');
    m.x = num2cell(x); m.y = num2cell(y);
    m.marker = name;
    m.size = num2cell(repmat(sizes, 1, n / numel(sizes)));
    m.values = num2cell(values);
    m.alpha = h.MarkerFaceAlpha;
    made = {onScale(m, ax)};
    return
end
face = pointColors(bag, h, h.MarkerFaceColor, h.MarkerFaceAlpha, n);
edge = pointColors(bag, h, h.MarkerEdgeColor, h.MarkerEdgeAlpha, n);
m = newMark(id, 'points');
m.x = num2cell(x); m.y = num2cell(y);
m.marker = name;
if isscalar(sizes), m.size = sizes; else, m.size = num2cell(sizes); end
m.face = face; m.edge = edge;
m.edge_width = h.LineWidth;
made = {m};
end

function out = pointColors(bag, h, spec, alpha, n)
out = NaN;
if ischar(spec)
    switch spec
        case 'none', return
        case 'flat', spec = h.CData;
        otherwise, tavotto_rx.refuse(bag, 'marker color', spec); return
    end
end
if isequal(size(spec), [1 3])
    out = tavotto_rx.color(spec, alpha);
elseif isequal(size(spec), [n 3])
    out = cell(1, n);
    for k = 1:n
        out{k} = tavotto_rx.color(spec(k, :), alpha);
    end
else
    tavotto_rx.refuse(bag, 'colormapped scatter');
end
end

function made = barMark(h, bars, view, bag, id)
tavotto_rx.internal(bag);
made = {};
% 同一次 bar 调用画出的几层是一组（BarPeerID）；单独的几次调用互不相干，可以互相叠住
peers = bars(arrayfun(@(b) b.BarPeerID == h.BarPeerID, bars));
if any(arrayfun(@(b) ~strcmp(b.Visible, 'on'), peers)), tavotto_rx.refuse(bag, 'hidden bar in a group'); return, end
if ~strcmp(h.LineStyle, '-') && ~strcmp(h.LineStyle, 'none'), tavotto_rx.refuse(bag, 'dashed bar edge'); end
across = 'X'; if strcmp(h.Horizontal, 'on'), across = 'Y'; end
pos = numbers(bag, onRuler(h, h.XEndPoints, across), 'XEndPoints');
top = numbers(bag, h.YEndPoints, 'YEndPoints');
n = numel(pos);
if n == 0 || numel(top) ~= n, tavotto_rx.refuse(bag, 'empty bar'); return, end
% 每根柱占的格宽：分组时是组内相邻两层的间距（量出来的），其余是自己的最小类间距
if strcmp(h.BarLayout, 'grouped') && numel(peers) > 1
    slot = abs(diff(numbers(bag, onRuler(h, [peers(1).XEndPoints(1), peers(2).XEndPoints(1)], across), 'XEndPoints')));
elseif numel(unique(pos)) > 1
    slot = min(diff(unique(pos)));
else
    slot = 1;
end
if ~(slot > 0), tavotto_rx.refuse(bag, 'bar width unknown'); return, end
base = repmat(h.BaseValue, 1, n);
if ~strcmp(h.BarLayout, 'grouped')
    y = numbers(bag, h.YData, 'YData');
    if h.BaseValue ~= 0, tavotto_rx.refuse(bag, 'stacked bars with base value'); return, end
    if numel(y) ~= n, tavotto_rx.refuse(bag, 'bar lengths'); return, end
    base = top - y;
end
horizontal = strcmp(h.Horizontal, 'on');
face = h.FaceColor;
if ischar(face) && strcmp(face, 'flat'), face = h.CData; end
if isequal(size(face), [n 3])
    faces = cell(1, n);
    for k = 1:n, faces{k} = tavotto_rx.color(face(k, :), h.FaceAlpha); end
elseif (ischar(face) && strcmp(face, 'none')) || isequal(size(face), [1 3])
    faces = tavotto_rx.color(face, h.FaceAlpha);
else
    tavotto_rx.refuse(bag, 'bar face color'); return
end
edge = h.EdgeColor;
if ischar(edge) && ~strcmp(edge, 'none'), tavotto_rx.refuse(bag, 'bar edge color', edge); return, end
if strcmp(h.LineStyle, 'none'), edge = 'none'; end
m = newMark(id, 'bars');
m.pos = num2cell(pos);
m.width = h.BarWidth * slot;
m.top = num2cell(top);
if horizontal, m.orient = 'h'; else, m.orient = 'v'; end
m.face = faces;
m.edge = tavotto_rx.color(edge, h.EdgeAlpha);
m.edge_width = h.LineWidth;
m.base = num2cell(base);
made = {m};
end

function m = baselineMark(h, id)
b = h.BaseLine;
m = newMark([id '-base'], 'rules');
if isprop(h, 'Horizontal') && strcmp(h.Horizontal, 'on'), m.orient = 'v'; else, m.orient = 'h'; end
m.at = h.BaseValue;
m.line = tavotto_rx.line(b.Color, b.LineWidth, b.LineStyle);
end

function made = textMark(h, view, bag, id)
made = {};
ax = ancestor(h, 'axes');
if isempty(h.String), return, end
if ~strcmp(h.BackgroundColor, 'none') || ~strcmp(h.EdgeColor, 'none'), tavotto_rx.refuse(bag, 'text box'); end
p = h.Position;
switch h.Units
    case 'data'
        x = tavotto_rx.plain(p(1), ax.XAxis); y = tavotto_rx.plain(p(2), ax.YAxis(min(end, 1 + strcmp(ax.YAxisLocation, 'right'))));
    case 'normalized'
        if view.x.log || view.y.log, tavotto_rx.refuse(bag, 'normalized text on log axis'); return, end
        x = view.x.limits(1) + p(1) * diff(view.x.limits);
        y = view.y.limits(1) + p(2) * diff(view.y.limits);
    otherwise
        tavotto_rx.refuse(bag, 'text units', h.Units); return
end
if ~isnumeric(x), tavotto_rx.refuse(bag, 'data type', class(x)); return, end
m = newMark(id, 'text');
m.x = {x}; m.y = {y};
style = tavotto_rx.textStyle(h, tavotto_rx.family(bag, h.FontName));
style.rotation = h.Rotation;
for f = fieldnames(style)'
    m.(f{1}) = style.(f{1});
end
m.ha = h.HorizontalAlignment;
% 摆在来源的基线上：各种竖直对齐换算成“锚点到基线”的偏移（pt）
[m.dx, m.dy] = baselineShift(bag, h, style);
m.va = 'baseline';
m = tavotto_rx.withText(m, bag, h.String, h.Interpreter);
m.text = {m.text};
if isfield(m, 'math'), m.math = {m.math}; end
m.box = NaN;
% 缺省不裁剪，可以伸到绘图框外；脚本要求裁剪而又真的伸出去的不支持
old = h.Units;
restore = onCleanup(@() set(h, 'Units', old));
h.Units = 'points';
e = h.Extent;
if strcmp(h.Clipping, 'on') && (e(1) < 0 || e(2) < 0 || e(1) + e(3) > view.rect(3) || e(2) + e(4) > view.rect(4))
    tavotto_rx.refuse(bag, 'clipped text');
end
made = {m};
end

function [dx, dy] = baselineShift(bag, h, style)
% R2025a 矢量导出实测：top / bottom / cap / middle 落在字体自身的上伸、下伸与大写高上。
% 200% 缩放下三种字体全部对齐方式误差 <= 0.41 pt；100% 下 MATLAB 按屏幕像素取整，最多偏
% 0.75 pt，由读图端按导出页校准
dx = 0; dy = 0;
align = h.VerticalAlignment;
if strcmp(align, 'baseline'), return, end
if numel(cellstr(h.String)) > 1
    tavotto_rx.refuse(bag, 'aligned multiline text', align); return
end
switch lower(style.family)
    case {'arial', 'helvetica'}, m = [0.905 0.212 0.716];
    case {'times new roman', 'times'}, m = [0.891 0.216 0.662];
    case {'courier new', 'courier'}, m = [0.833 0.300 0.571];
    case 'simsun', m = [0.859 0.141 0.683];
    case 'simhei', m = [0.859 0.141 0.688];
    case 'microsoft yahei', m = [1.058 0.262 0.757];
    otherwise, tavotto_rx.refuse(bag, 'text alignment with unmeasured font', style.family); return
end
if strcmp(align, 'cap') && tavotto_rx.scripted(h)
    tavotto_rx.refuse(bag, 'aligned formula text', align); return
end
switch align
    case 'top', off = -m(1);
    case 'cap', off = -m(3);
    case 'middle', off = -(m(1) - m(2)) / 2;
    case 'bottom', off = m(2);
    otherwise, tavotto_rx.refuse(bag, 'text VerticalAlignment', align); return
end
off = off * style.size;
if tavotto_rx.scripted(h)
    [sup, sub] = tavotto_rx.scriptExtra(h, m(1), m(2), style.size);
    switch align
        case 'top', off = off - sup;
        case 'middle', off = off + (sub - sup) / 2;
        case 'bottom', off = off + sub;
    end
end
dx = -off * sind(h.Rotation);
dy = off * cosd(h.Rotation);
end

function kids = onSide(ax, kids, side, bag)
% yyaxis：allchild 列出两侧全部对象，Children 只给当前一侧的（不含藏起句柄的，要临时放开）
old = get(groot, 'ShowHiddenHandles');
restore = onCleanup(@() set(groot, 'ShowHiddenHandles', old));
set(groot, 'ShowHiddenHandles', 'on');
other = setdiff({'left', 'right'}, side);
yyaxis(ax, other{1});
theirs = num2cell(ax.Children);
yyaxis(ax, side);
mine = num2cell(ax.Children);
among = @(list, h) any(cellfun(@(q) isequal(q, h), list));
keep = arrayfun(@(h) among(mine, h), kids);
for k = find(~keep(:))'
    if ~among(theirs, kids(k)), tavotto_rx.refuse(bag, 'yyaxis object without a side', class(kids(k))); end
end
kids = kids(keep);
end

function out = minorTicks(ax, view)
% 次刻度线：贴边短线（长度向外为负）
out = {};
sides = {'b', 't'; 'l', 'r'};
colors = {ax.XColor, ax.YColor};
locations = {ax.XAxisLocation, ax.YAxisLocation};
for d = 1:2
    values = view.minor{d};
    if isempty(values), continue, end
    if view.box && ~(d == 2 && ~isempty(view.pair)), edges = sides(d, :); else
        near = strcmp(locations{d}, {'bottom', 'left'});
        edges = sides(d, 2 - near(d));
    end
    % 次刻度长是主刻度的一半还是别的值待实测
    len = view.outward / 2;
    if strcmp(ax.TickDir, 'out'), len = -len; end
    for e = 1:numel(edges)
        m = newMark(sprintf('minor-%d-%s', d, edges{e}), 'segments');
        m.edge = edges{e};
        m.at = num2cell(values(:)');
        m.length = len;
        m.line = tavotto_rx.line(colors{d}, ax.LineWidth, '-');
        out{end + 1} = m; %#ok<AGROW>
    end
end
end
