function [guide, marks] = tavotto_recipe_legend(lg, series, marks, view, bag, stretch)
%TAVOTTO_RECIPE_LEGEND  图例 → guides 条目，并给对应系列写 label / keys。
%   逐项落点没有公开接口。这里读未公开的 lg.EntryContainer（R2025a 实测），
%   对不上任何一条检查就拒绝。
guide = [];
if ~strcmp(lg.Visible, 'on'), return, end
if ~isempty(lg.Title.String), tavotto_rx.refuse(bag, 'legend title'); return, end
drawnow;
rect = tavotto_rx.drawn(lg) .* [stretch stretch];
page = view.page;
if any(rect(1:2) < -0.5) || any(rect(1:2) + rect(3:4) > page + 0.5)
    tavotto_rx.refuse(bag, 'legend outside the figure'); return
end
try
    nodes = lg.EntryContainer.NodeChildren;
    family = tavotto_rx.family(bag, lg.FontName);
    entries = cell(1, numel(nodes));
    used = {};
    % 版面按 R2025a 矢量导出量得（4 种字号 × 5 类图例 × 100% 与 200% 缩放）：行等高，
    % 上下留白 1.3125 pt；图标列左缘、基线位置随设备像素大小变；图标高 = 0.725 行高
    u = tavotto_rx.unit();
    if u < 0.5, left = 2.87; drop = lg.FontSize / 3; else, left = 3.25; drop = lg.FontSize / 3 + 0.5; end
    % 版面信息给每项的左缘与上缘（占图例宽高的比例）；项按列优先排
    edges = arrayfun(@(n) [n.LayoutInfo.LeftEdge, -n.LayoutInfo.TopEdge], nodes, 'UniformOutput', false);
    edges = round(vertcat(edges{:}), 4);
    [~, inOrder] = sortrows(edges);
    tops = unique(edges(:, 2));
    row = (rect(4) - 2.625) / numel(tops);
    % 画图时各列按均分填（前几列多一项）；MATLAB 是每列填满 ceil(n/列数)，两者不同时还画不对
    [~, ~, column] = unique(edges(:, 1));
    counts = accumarray(column(:), 1)';
    n = numel(nodes); c = numel(counts);
    even = floor(n / c) + ((1:c) <= mod(n, c));
    assert(isequal(counts, even), 'tavotto:legend', '这种分列的图例还不支持');
    icon = 0.725 * row;
    % 图标列宽：有线或色块的图例是 ItemTokenSize(1)；只有记号时收窄到图标高
    kinds = {};
    for k = 1:numel(series), kinds = [kinds, cellfun(@(m) m.kind, marks(series(k).marks), 'UniformOutput', false)]; end %#ok<AGROW>
    narrow = all(strcmp(kinds, 'points'));
    column = lg.ItemTokenSize(1);
    if narrow, column = icon; end
    % 按版面里的实际位置走（堆叠面积图的图例与绘制顺序相反）
    for k = 1:numel(nodes)
        node = nodes(inOrder(k));
        at = find(arrayfun(@(s) s.handle == node.Object, series), 1);
        assert(~isempty(at), 'tavotto:legend', '图例项对不上系列');
        % stem 的图例键记号在线的右端，配方的键表达不了
        assert(~isa(node.Object, 'matlab.graphics.chart.primitive.Stem'), 'tavotto:legend', 'stem 的图例还不支持');
        name = char(node.Object.DisplayName);
        assert(~any(strcmp(used, name)), 'tavotto:legend', '图例里有同名的两项');
        used{end + 1} = name; %#ok<AGROW>
        keys = struct('colour', name);
        item = struct('label', name, 'keys', keys);
        item = tavotto_rx.withText(item, bag, name, lg.Interpreter);
        item.label = item.text;
        item = rmfield(item, 'text');

        info = node.LayoutInfo;
        line = find(tops == edges(inOrder(k), 2), 1);
        assert(abs((1 - info.TopEdge) * rect(4) / row - (line - 1)) < 0.5, 'tavotto:legend', '图例行位置对不上');
        middle = rect(2) + rect(4) - 1.3125 - row * (line - 0.5);
        x = rect(1) + info.LeftEdge * rect(3) + left;
        item.key_at = [x + column / 2, middle];
        item.label_at = [x + column + 2.25, middle - drop];

        swatch = struct('line', NaN, 'marker', NaN, 'patch', NaN, 'strokes', {{}});
        for j = series(at).marks
            m = marks{j};
            % 只有这几类进图例键；柱图的基线之类不算
            if ~any(strcmp(m.kind, {'line', 'points', 'errorbars', 'bars', 'band', 'polygons', 'boxes', 'contours'})), continue, end
            marks{j}.label = item.label;
            if isfield(item, 'math'), marks{j}.math = item.math; end
            marks{j}.keys = keys;
            switch m.kind
                case 'line'
                    swatch.line = m.line;
                    if isstruct(m.marker)
                        % 带线记号的图例里，记号不超过图例字号
                        swatch.marker = capped(m.marker, node.Object, lg.FontSize);
                    end
                case 'errorbars'
                    % 误差棒键：横线上叠一根竖须（高 = 图标高）和两个帽（宽 = min(CapSize, 6)）
                    assert(strcmp(m.orient, 'v'), 'tavotto:legend', '横向误差棒的图例还不支持');
                    swatch.line = m.line;
                    x = [0.5 - 3 / column, 0.5 + 3 / column];
                    y = 0.5 + [-0.5, 0.5] * icon / lg.FontSize;
                    swatch.more = {struct('line', m.line, 'strokes', ...
                        {{[0.5 y(1) 0.5 y(2)], [x(1) y(1) x(2) y(1)], [x(1) y(2) x(2) y(2)]}})};
                case 'points'
                    swatch.marker = struct('marker', m.marker, 'size', first(m.size), ...
                        'face', first(m.face), 'edge', first(m.edge), 'edge_width', m.edge_width);
                    if isa(node.Object, 'matlab.graphics.chart.primitive.Scatter')
                        % scatter 的图例记号不随数据点大小，量得直径 6（各记号形状照同一比例）
                        swatch.marker.size = 6 * swatch.marker.size / sqrt(double(node.Object.SizeData(1)));
                        swatch.marker.fixed = true;
                    elseif narrow
                        % 只有记号的图例里，记号不超过图标高
                        swatch.marker = capped(swatch.marker, node.Object, icon);
                    else
                        swatch.marker = capped(swatch.marker, node.Object, lg.FontSize);
                    end
                case {'bars', 'boxes'}
                    edge = NaN;
                    if ischar(m.edge), edge = struct('color', m.edge, 'width', m.edge_width, 'dash', NaN); end
                    h = icon / lg.FontSize;
                    swatch.patch = struct('face', first(m.face), 'edge', edge, 'box', [0, (1 - h) / 2, 1, h]);
                case 'contours'
                    % 三个同心椭圆，宽高按 1、2/3、1/3；由外到内取色表的首、中、尾，与高度和色阶范围无关
                    swatch.rings = true;
                    h = icon / lg.FontSize;
                    swatch.patch = struct('face', NaN, 'edge', NaN, 'box', [0, (1 - h) / 2, 1, h]);
                case {'band', 'polygons'}
                    if strcmp(m.kind, 'polygons'), edge = m.line;
                    elseif isstruct(m.edge), edge = m.edge.high;
                    else, edge = NaN;
                    end
                    if isstruct(edge), edge = struct('color', edge.color, 'width', edge.width, 'dash', edge.dash); end
                    h = icon / lg.FontSize;
                    swatch.patch = struct('face', m.face, 'edge', edge, 'box', [0, (1 - h) / 2, 1, h]);
            end
        end
        assert(isstruct(swatch.line) || isstruct(swatch.marker) || isstruct(swatch.patch), ...
            'tavotto:legend', '这一类图例项还不支持');
        if isstruct(swatch.line)
            swatch.strokes = {[0 0.5 1 0.5]};   % 图例线横贯整个图标列
        end
        item.swatch = swatch;
        entries{k} = item;
    end
    assert(~isempty(entries), 'tavotto:legend', '空图例');
    text = tavotto_rx.textStyle(struct('FontUnits', 'points', 'FontSize', lg.FontSize, ...
        'Color', lg.TextColor, 'FontWeight', lg.FontWeight, 'FontAngle', lg.FontAngle), family);
    text.ha = 'left';
    text.va = 'center';
    guide = struct('kind', 'legend', 'rect', rect, 'title', NaN, 'entries', {entries}, ...
        'columns', lg.NumColumns, 'key_size', [lg.ItemTokenSize(1), lg.FontSize], 'spacing', 0, ...
        'background', NaN, 'border', NaN, 'key_background', NaN, 'entry_text', text);
    if strcmp(lg.Box, 'on')
        guide.background = tavotto_rx.color(lg.Color, 1);
        guide.border = tavotto_rx.line(lg.EdgeColor, lg.LineWidth, '-');
    else
        % 无框图例：底色是否仍然画出待实测
        guide.background = NaN;
    end
catch err
    tavotto_rx.refuse(bag, 'legend', err.message);
    guide = [];
end
end

function v = first(v)
if iscell(v), v = v{1}; end
end

function spot = capped(spot, object, cap)
% MarkerSize 超过 cap 的按 cap 画；max 是 cap 对应的记号直径，打开后改小系列记号时示意跟着小
spot.max = cap * spot.size / object.MarkerSize;
spot.size = min(spot.size, spot.max);
end
