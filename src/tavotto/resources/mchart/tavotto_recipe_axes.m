function [panel, view] = tavotto_recipe_axes(fig, ax, bag, stretch)
%TAVOTTO_RECIPE_AXES  单个直角坐标区 → panels[0]，并给系列换算用的 view。未运行过。
%   前提：fig.Units 已是 points。坐标区单位一概不改：改了 MATLAB 会重排版面，与导出的不一样。拒绝到无法继续时 panel 为空。
panel = [];
view = struct();
view.texts = {};
drawnow;

hidden = strcmp(ax.Visible, 'off');   % axis off：框、刻度、轴名、网格、底色都不画，标题照画
expect(bag, ax, 'Clipping', 'on');
if ~isequal(ax.View, [0 90]), tavotto_rx.refuse(bag, '3-D view'); end
if ~isequal(ax.Parent, fig) && ~(isa(ax.Parent, 'matlab.graphics.layout.TiledChartLayout') && isequal(ax.Parent.Parent, fig))
    tavotto_rx.refuse(bag, 'layout container', class(ax.Parent)); return
end
plain = @(r) isa(r, 'matlab.graphics.axis.decorator.NumericRuler') || isa(r, 'matlab.graphics.axis.decorator.CategoricalRuler');
if numel(ax.YAxis) ~= 1 || ~plain(ax.XAxis) || ~plain(ax.YAxis)
    if numel(ax.YAxis) == 2
        tavotto_rx.refuse(bag, 'yyaxis 双纵轴');
    else
        for r = {ax.XAxis, ax.YAxis}
            switch class(r{1})
                case 'matlab.graphics.axis.decorator.DatetimeRuler', tavotto_rx.refuse(bag, '日期坐标轴');
                case 'matlab.graphics.axis.decorator.DurationRuler', tavotto_rx.refuse(bag, '时长坐标轴');
                case {'matlab.graphics.axis.decorator.NumericRuler', 'matlab.graphics.axis.decorator.CategoricalRuler'}
                otherwise, tavotto_rx.refuse(bag, 'axis type', class(r{1}));
            end
        end
    end
    return
end
if strcmp(ax.DataAspectRatioMode, 'manual') || strcmp(ax.PlotBoxAspectRatioMode, 'manual')
    tavotto_rx.refuse(bag, 'fixed aspect ratio');   % InnerPosition 不再是绘图框
end
if ~isempty(ax.Subtitle.String), tavotto_rx.refuse(bag, 'subtitle'); end

rect = tavotto_rx.place(ax) .* [stretch stretch];
% 色条落点要在下面改版面量刻度之前读：改过坐标区位置后色条会挪一个像素
barRect = [];
if isprop(ax, 'Colorbar') && ~isempty(ax.Colorbar), barRect = tavotto_rx.place(ax.Colorbar) .* [stretch stretch]; end
family = tavotto_rx.family(bag, ax.FontName);
box = strcmp(ax.Box, 'on');
if box && ~isequal(ax.XColor, ax.YColor)
    tavotto_rx.refuse(bag, 'box with two axis colors');
end
if ~any(strcmp(ax.TickDir, {'in', 'out'})), tavotto_rx.refuse(bag, 'TickDir', ax.TickDir); end
tickLength = ax.TickLength(1) * max(rect(3:4));
outward = strcmp(ax.TickDir, 'out') * tickLength;
pads = tickPads(ax, outward, rect);
top = strcmp(ax.Layer, 'top');

assert(all(isfinite(rect)) && all(rect(3:4) > 0), 'tavotto:rect', '绘图框尺寸不是正数');
view.rect = rect;
view.family = family;
view.box = box;

names = {'x', 'y'};
minor = cell(1, 2);
axisSpec = cell(1, 2);
for d = 1:2
    U = upper(names{d});
    ruler = ax.([U 'Axis']);
    named = isa(ruler, 'matlab.graphics.axis.decorator.CategoricalRuler');
    if named
        % 分类轴的数值范围（含两端留白）只有未公开属性给得出
        tavotto_rx.internal(bag);
        try
            lim = ruler.NumericLimits;
        catch
            tavotto_rx.refuse(bag, '分类坐标轴', 'limits unreadable'); return
        end
    else
        lim = ruler.Limits;
    end
    islog = strcmp(ax.([U 'Scale']), 'log');
    dirRev = strcmp(ax.([U 'Dir']), 'reverse');
    color = ax.([U 'Color']);
    if ischar(color), tavotto_rx.refuse(bag, 'hidden axis', U); return, end
    if ~hidden, expect(bag, ruler, 'Visible', 'on'); end
    if d == 1, side = ax.XAxisLocation; defaultSide = 'bottom'; else, side = ax.YAxisLocation; defaultSide = 'left'; end
    if strcmp(side, 'origin'), tavotto_rx.refuse(bag, 'axis at origin', U); return, end
    if box && ~strcmp(side, defaultSide), tavotto_rx.refuse(bag, 'box with moved axis', U); end

    spec = struct();
    spec.scale = 'linear';
    if islog
        spec.scale = 'log';
        spec.base = 10;
        if lim(1) <= 0 || isinf(lim(2)), tavotto_rx.refuse(bag, 'log limits', U); end
    end
    if dirRev, spec.limits = lim([2 1]); else, spec.limits = lim; end
    if any(~isfinite(spec.limits)), tavotto_rx.refuse(bag, 'infinite limits', U); end

    at = ax.([U 'Tick']);
    if named, at = ruler2num(at, ruler); end
    labels = cellstr(ax.([U 'TickLabel']));
    % 手设刻度可以落在范围外：不画；此时 TickLabel 有时只给范围内的那几个
    seen = at >= lim(1) & at <= lim(2);
    if numel(labels) == numel(at), labels = labels(seen); end
    at = at(seen);
    if isempty(labels) || all(cellfun(@isempty, labels))
        show = false;
        labels = repmat({''}, 1, numel(at));
    else
        show = true;
        if numel(labels) ~= numel(at), tavotto_rx.refuse(bag, 'tick label count', U); return, end
    end
    ticks = {};
    for k = 1:numel(at)
        if at(k) < lim(1) || at(k) > lim(2), continue, end
        item = struct('at', at(k));
        item = tavotto_rx.withText(item, bag, labels{k}, ax.TickLabelInterpreter);
        item.label = item.text;
        item = rmfield(item, 'text');
        ticks{end + 1} = item; %#ok<AGROW>
    end
    spec.ticks = ticks;
    spec.minor = {};
    if strcmp(ax.([U 'MinorTick']), 'on')
        % 契约里的次刻度不画记号；记号另写成贴边短线
        values = ruler.MinorTickValues;
        minor{d} = values(values >= lim(1) & values <= lim(2));
    end
    spec.side = side;
    spec.show_labels = show;
    line = tavotto_rx.line(color, ax.LineWidth, '-');
    if box, spec.line = NaN; else, spec.line = line; end
    spec.tick = struct('length', tickLength, 'width', ax.LineWidth, 'color', line.color, 'direction', ax.TickDir, 'cap', 'square');   % 矢量导出里刻度线是方头
    if show
        style = struct('size', ruler.FontSize, 'color', line.color, 'weight', ax.FontWeight, ...
            'style', ax.FontAngle, 'family', family, 'rotation', 0, 'pad', pads(d));
        if d == 1
            style.ha = 'center';
            if ~strcmp(side, 'bottom')
                tavotto_rx.refuse(bag, 'x axis labels on top');   % 落点没量过
                style.va = 'baseline';
            else
                style.va = 'baseline';   % 落点由打开时的自动标定从导出页量
                formula = cellfun(@(t) isfield(t, 'math'), ticks);
                if any(formula) && ~all(formula), tavotto_rx.refuse(bag, 'mixed formula tick labels'); end
            end
        else
            if strcmp(side, 'left'), style.ha = 'right'; else, style.ha = 'left'; end
            formula = cellfun(@(t) isfield(t, 'math'), ticks);
            if any(formula) && ~all(formula), tavotto_rx.refuse(bag, 'mixed formula tick labels'); end
            style.va = 'baseline';
        end
        angle = ax.([U 'TickLabelRotation']);
        if angle ~= 0
            if ~strcmp(side, defaultSide)
                tavotto_rx.refuse(bag, 'rotated tick labels', [U ' moved axis']);
            else
                style = rotatedTicks(bag, style, U, angle, ticks);
            end
        end
        spec.tick_text = style;
    end
    spec.grid = gridLine(bag, ax, U, rect);
    spec.minor_grid = NaN;
    if strcmp(ax.([U 'MinorGrid']), 'on')
        spec.minor_grid = gridStyle(bag, ax, U, rect, 'Minor', ax.MinorGridLineStyle, ax.MinorGridColor, ax.MinorGridAlpha);
        values = ruler.MinorTickValues;
        spec.minor = num2cell(values(values >= lim(1) & values <= lim(2)));
    end
    spec.title = axisTitle(bag, ax.([U 'Label']), rect);
    axisSpec{d} = spec;

    view.(names{d}) = struct('limits', spec.limits, 'log', islog);
end
if hidden
    for d = 1:2
        spec = axisSpec{d};
        if isfield(spec, 'tick_text'), spec = rmfield(spec, 'tick_text'); end
        spec.ticks = {}; spec.minor = {}; spec.show_labels = false;
        spec.line = NaN; spec.tick = NaN; spec.grid = NaN; spec.minor_grid = NaN; spec.title = NaN;
        axisSpec{d} = spec;
    end
    minor = cell(1, 2);
    box = false;
    view.box = false;
end
view.minor = minor;
view.outward = tickLength;
view.colorbar = [];
if isprop(ax, 'Colorbar') && ~isempty(ax.Colorbar) && strcmp(ax.Colorbar.Visible, 'on')
    view.colorbar = colorbarGuide(bag, ax, ax.Colorbar, barRect);
end

panel = struct();
panel.id = 'p1';
panel.rect = rect;
panel.facecolor = tavotto_rx.color(ax.Color, 1);
panel.hidden = hidden;
if hidden, panel.facecolor = NaN; end
panel.background_line = NaN;
panel.border = NaN;
panel.coord = struct('kind', 'cartesian');
panel.x = axisSpec{1};
panel.y = axisSpec{2};
panel.x2 = NaN;
panel.y2 = NaN;
if box
    panel.border = tavotto_rx.line(ax.XColor, ax.LineWidth, '-');
    % Box on：对边也有刻度线、没有文字（待实测）
    panel.x2 = mirrored(axisSpec{1}, 'top');
    panel.y2 = mirrored(axisSpec{2}, 'right');
end
panel.strips = {};
% 面板不裁（裁剪开着引擎会把边框线宽减半）；超出范围的曲线在系列上单独裁
panel.clip = false;
panel.ontop = ~hidden && top && (strcmp(ax.XGrid, 'on') || strcmp(ax.YGrid, 'on'));
% 默认框与刻度线垫在数据之下
panel.frame_below = ~top && ~tavotto_rx.rulerOnTop(ax, bag);

if ~isempty(ax.Title.String)
    title = axisTitle(bag, ax.Title, rect);
    title.role = 'title';
    view.texts = {title};
end
for d = 1:2
    U = upper(names{d});
    ruler = ax.([U 'Axis']);
    if isa(ruler, 'matlab.graphics.axis.decorator.NumericRuler') && ruler.Exponent ~= 0
        item = multiplier(bag, ax, U, rect, axisSpec);
        if ~isempty(item), panel.(names{d}).multiplier = item; end
    end
end
end

function expect(bag, h, prop, want)
if ~strcmp(h.(prop), want)
    tavotto_rx.refuse(bag, [class(h) ' ' prop], char(h.(prop)));
end
end

function out = mirrored(spec, side)
out = spec;
out.side = side;
out.show_labels = false;
out.mirror = true;
if isfield(out, 'multiplier'), out = rmfield(out, 'multiplier'); end
out.title = NaN;
out.grid = NaN;
end

function out = gridLine(bag, ax, U, rect)
out = NaN;
if ~strcmp(ax.([U 'Grid']), 'on'), return, end
out = gridStyle(bag, ax, U, rect, '', ax.GridLineStyle, ax.GridColor, ax.GridAlpha);
end

function out = gridStyle(bag, ax, U, rect, which, style, color, alpha)
out = NaN;
if strcmp(style, 'none'), return, end
name = [which 'GridLineWidth'];
if isprop(ax, name), width = ax.(name); else, width = ax.LineWidth; end
if ~strcmp(style, '-') && width > 1.25 && width < 1.5
    tavotto_rx.refuse(bag, 'dashed grid', sprintf('%s %g', U, width)); return
end
out = tavotto_rx.line(color, width, style, alpha);
if strcmp(style, '-'), return, end
% MATLAB 虚线网格的起笔端（R2025a 实测三种线型）：两轴都线性时竖线从上往下、横线从左往右，
% 任一轴是对数时正好反过来。建图端固定从下往上、从左往右，反向的换相位。
logged = strcmp(ax.XScale, 'log') || strcmp(ax.YScale, 'log');
if (U == 'X') ~= logged
    if U == 'X', span = rect(4); else, span = rect(3); end
    out.offset = mod(out.dash(1) - span, sum(out.dash));
    out.dash = [out.dash(1), fliplr(out.dash(2:end))];
end
end

function out = multiplier(bag, ax, U, rect, specs)
% 刻度的公共倍数（×10^n），交给建图端的刻度格式器。没有公开接口给它的落点：读未公开的 SecondaryLabel（R2025a 实测），
% 版式与带上标的文字一样。只核过下方 x 轴（右上对齐）与左侧 y 轴（左下对齐）、方向正常。
out = [];
try
    h = ax.([U 'Axis']).SecondaryLabel;
    shown = strcmp(h.Visible, 'on') && ~isempty(strjoin(cellstr(h.String), ''));
    if ~shown, return, end
    p = h.Position;
    units = h.Units;
    align = [h.HorizontalAlignment ' ' h.VerticalAlignment];
catch
    tavotto_rx.refuse(bag, 'axis exponent', U); return
end
tavotto_rx.internal(bag);
if U == 'X', want = 'right top'; else, want = 'left bottom'; end
m = tavotto_rx.metrics(tavotto_rx.family(bag, h.FontName));
if ~strcmp(units, 'data') || ~strcmp(align, want) || h.Rotation ~= 0 || any(isnan(m)) || ...
        strcmp(ax.([U 'Dir']), 'reverse') || numel(cellstr(h.String)) ~= 1
    tavotto_rx.refuse(bag, 'axis exponent', U); return
end
at = zeros(1, 2);
for d = 1:2
    lim = specs{d}.limits;   % 反向轴的两端已经对调，按画面方向取比例即可
    v = p(d);
    if strcmp(specs{d}.scale, 'log'), lim = log10(lim); v = log10(v); end
    at(d) = rect(d) + (v - lim(1)) / (lim(2) - lim(1)) * rect(d + 2);
end
out = tavotto_rx.textStyle(h, tavotto_rx.family(bag, h.FontName));
[sup, sub] = tavotto_rx.scriptExtra(h, m(1), m(2), out.size);
out.exponent = double(ax.([U 'Axis']).Exponent);
% 倍数只对「标签 = 数值 ÷ 10^n」成立；手写的刻度文字配不上
spec = specs{1 + (U == 'Y')};
for k = 1:numel(spec.ticks)
    value = str2double(strrep(spec.ticks{k}.label, char(8722), '-'));
    if ~(abs(value * 10 ^ out.exponent - spec.ticks{k}.at) <= 1e-6 * max(abs(spec.ticks{k}.at), 10 ^ out.exponent))
        tavotto_rx.refuse(bag, 'axis exponent', [U ' custom tick labels']); out = []; return
    end
end
out.x = at(1);
if U == 'X'
    out.ha = 'right';
    out.y = at(2) - sup - m(1) * out.size;
else
    out.ha = 'left';
    out.y = at(2) + m(2) * out.size + sub;
end
out.va = 'baseline';
out = tavotto_rx.withText(out, bag, h.String, h.Interpreter);
end

function out = axisTitle(bag, h, rect)
% 轴标题 / 图标题：锚点取量到的外框中心
out = NaN;
if isempty(h.String), return, end
if ~strcmp(h.Visible, 'on') || ~strcmp(h.BackgroundColor, 'none') || ~strcmp(h.EdgeColor, 'none')
    tavotto_rx.refuse(bag, 'title decoration');
end
old = h.Units;
restore = onCleanup(@() set(h, 'Units', old));
h.Units = 'points';
e = h.Extent;
out = tavotto_rx.textStyle(h, tavotto_rx.family(bag, h.FontName));
out.rotation = h.Rotation;
out.x = rect(1) + e(1) + e(3) / 2;
out.y = rect(2) + e(2) + e(4) / 2;
out.ha = 'center';
out.va = 'center';
out = tavotto_rx.withText(out, bag, h.String, h.Interpreter);
formula = tavotto_rx.scripted(h);
sup = 0; sub = 0;
if formula
    % 公式轴标题直接锚在基线上：x 轴标题顶边固定（上标把基线压低），左侧 y 轴标题底边固定（下标把基线推远）
    p = h.Position;
    m = tavotto_rx.metrics(out.family);
    [sup, sub] = tavotto_rx.scriptExtra(h, m(1), m(2), out.size);
    if numel(cellstr(h.String)) ~= 1
        tavotto_rx.refuse(bag, 'formula in axis title', 'multiline');
    elseif any(isnan(m))
        tavotto_rx.refuse(bag, 'formula in axis title', out.family);
    elseif h.Rotation == 0 && strcmp(h.VerticalAlignment, 'top')
        out.y = rect(2) + p(2) - sup - m(1) * out.size;
        out.va = 'baseline';
    elseif h.Rotation == 90 && strcmp(h.VerticalAlignment, 'bottom')
        out.x = rect(1) + p(1) - sub - m(2) * out.size;
        out.va = 'baseline';
    elseif ~(h.Rotation == 0 && strcmp(h.VerticalAlignment, 'bottom'))
        tavotto_rx.refuse(bag, 'formula in axis title', h.VerticalAlignment);
    end
end
% 单行的图标题：锚点是外框下缘，按字体下伸摆基线（外框中心法偏 0.7 pt）
if strcmp(h.VerticalAlignment, 'bottom') && h.Rotation == 0 && numel(cellstr(h.String)) == 1
    switch lower(out.family)
        case {'arial', 'helvetica'}, desc = 0.212;
        case {'times new roman', 'times'}, desc = 0.216;
        case {'courier new', 'courier'}, desc = 0.300;
        case {'simsun', 'simhei'}, desc = 0.141;
        case 'microsoft yahei', desc = 0.262;
        otherwise, desc = NaN;
    end
    if ~isnan(desc)
        p = h.Position;
        out.y = rect(2) + p(2) + desc * out.size + sub;
        out.va = 'baseline';
    end
end
end

function pads = tickPads(ax, outward, rect)
% 刻度线外端到文字锚点的距离（pt）。没有公开接口给刻度文字的落点：暂时清掉轴标题与图标题，
% 用 TightInset（坐标区四周文字占的宽）反推。精度待实测，对不上就换量法，不加经验常数。
% TightInset 顺序：[左 下 右 上]
handles = [ax.XLabel, ax.YLabel];
strings = {handles(1).String, handles(2).String};
position = ax.InnerPosition;
if isprop(ax, 'PositionConstraint'), mode = 'PositionConstraint'; else, mode = 'ActivePositionProperty'; end
restore = onCleanup(@() restoreLabels(ax, handles, strings, mode, ax.(mode), ax.OuterPosition, position));
set(handles, 'String', '');
ax.InnerPosition = position;
drawnow;
% TightInset 用坐标区自己的单位，按绘图框换成 pt
inset = ax.TightInset .* repmat(rect(3:4) ./ position(3:4), 1, 2);
probe = text(ax, 0, 0, 'H', 'Units', 'points', 'FontName', ax.FontName, 'FontSize', ax.XAxis.FontSize, ...
    'FontWeight', ax.FontWeight, 'FontAngle', ax.FontAngle, 'Visible', 'off');
dropProbe = onCleanup(@() delete(probe));
height = probe.Extent(4);
labels = cellstr(ax.YTickLabel);
width = 0;
for k = 1:numel(labels)
    probe.Interpreter = ax.TickLabelInterpreter;
    probe.String = labels{k};
    width = max(width, probe.Extent(3));
end
if strcmp(ax.XAxisLocation, 'top'), xi = inset(4); else, xi = inset(2); end
if strcmp(ax.YAxisLocation, 'right'), yi = inset(3); else, yi = inset(1); end
pads = [max(0, xi - height - outward), max(0, yi - width - outward)];
end

function style = rotatedTicks(bag, style, U, angle, ticks)
% 旋转的刻度文字：锚点是基线末端（负角度是起点），绕它旋转，与字宽无关。R2025a 矢量导出实测：
% 6–18 号、±30/45/60/90 度，残差 0.3 pt 内。gap 是刻度线外端到 90 度文字末端的距离。
sizes = [6 7 8 9 10 11 12 14 16 18];
fine = tavotto_rx.unit() < 0.5;
switch lower(style.family)
    case {'arial', 'helvetica'}
        ascent = 0.905; half = 0.3465; descent = 0.212;
        if fine, gaps = [1.24 1.26 1.65 2.67 3.69 4.08 4.38 4.82 4.88 5.69];
        else, gaps = [0.86 1.26 1.65 3.05 3.69 4.08 4.38 4.82 5.25 5.69]; end
    case {'times new roman', 'times'}
        ascent = 0.955; half = 0.3375; descent = 0.216;
        if fine, gaps = [0.86 0.88 1.28 2.30 3.31 3.71 3.63 4.44 4.50 4.57];
        else, gaps = [0.86 1.26 0.90 2.30 3.69 3.03 3.63 4.07 4.50 4.94]; end
    otherwise
        tavotto_rx.refuse(bag, 'rotated tick labels', style.family); return
end
at = find(abs(sizes - style.size) < 1e-6, 1);
plain = ~any(cellfun(@(t) isfield(t, 'math') || tavotto_rx.cjk(t.label) || contains(t.label, newline), ticks));
if isempty(at) || abs(angle) > 90 || ~plain || (U == 'Y' && angle == -90)
    tavotto_rx.refuse(bag, 'rotated tick labels', sprintf('%s %g', U, angle)); return
end
gap = gaps(at);
size = style.size;
style.rotation = angle;
style.va = 'baseline';
if angle > 0, style.ha = 'right'; else, style.ha = 'left'; end
if U == 'X'
    if abs(angle) == 90
        style.pad = gap;
        style.shift = sign(angle) * half * size;
    else
        style.pad = gap + ascent * size * cosd(angle);
        style.shift = ascent * size * sind(angle);
    end
else
    style.ha = 'right';
    if angle == 90
        style.ha = 'center';
        style.pad = gap + descent * size;
        style.shift = 0;
    else
        style.pad = gap - half * size * sind(angle);
        style.shift = -half * size * cosd(angle);
    end
end
end

function restoreLabels(ax, handles, strings, mode, value, outer, position)
for k = 1:numel(handles)
    handles(k).String = strings{k};
end
if strcmp(value, 'outerposition'), ax.OuterPosition = outer; else, ax.InnerPosition = position; end
ax.(mode) = value;
end

function out = colorbarGuide(bag, ax, cb, rect)
% 色条：右侧竖排与下方横排，R2025a 实测。刻度文字的落点是量出来的：
% 竖排左端 = 色条右边 + 1 像素 + 0.2×字号 + 常数；横排基线在色条底边（上移 1 像素）下方，只认量过的字体与字号。
out = [];
switch cb.Location
    case 'eastoutside', vertical = true;
    case 'southoutside', vertical = false;
    otherwise, tavotto_rx.refuse(bag, 'colorbar location', cb.Location); return
end
if ~strcmp(cb.TickDirection, 'in'), tavotto_rx.refuse(bag, 'colorbar TickDirection', cb.TickDirection); return, end
if ~strcmp(cb.AxisLocation, 'out'), tavotto_rx.refuse(bag, 'colorbar AxisLocation', cb.AxisLocation); return, end
if ~strcmp(ax.ColorScale, 'linear'), tavotto_rx.refuse(bag, 'log color scale'); return, end
ruler = cb.Ruler;
if ruler.Exponent ~= 0, tavotto_rx.refuse(bag, 'colorbar exponent'); return, end
if cb.Label.Rotation ~= ternary(vertical, 90, 0) && ~isempty(cb.Label.String)
    tavotto_rx.refuse(bag, 'colorbar label rotation'); return
end
map = ax.Colormap;
if size(map, 1) ~= 256, tavotto_rx.refuse(bag, 'colormap size', sprintf('%d', size(map, 1))); return, end

family = tavotto_rx.family(bag, cb.FontName);
size_ = cb.FontSize;
color = tavotto_rx.color(cb.Color, 1);
out = struct();
out.kind = 'colorbar';
out.rect = rect;
out.orient = ternary(vertical, 'vertical', 'horizontal');
stops = cell(1, 256);
for k = 1:256, stops{k} = {(k - 1) / 255, tavotto_rx.color(map(k, :), 1)}; end
out.cmap = stops;
out.limits = cb.Limits;
out.scale_type = 'linear';
if strcmp(cb.Direction, 'reverse'), out.reverse = true; end
at = cb.Ticks;
labels = cellstr(cb.TickLabels);
seen = at >= cb.Limits(1) & at <= cb.Limits(2);
if numel(labels) == numel(at), labels = labels(seen); end
at = at(seen);
if numel(labels) ~= numel(at), tavotto_rx.refuse(bag, 'colorbar tick label count'); out = []; return, end
ticks = cell(1, numel(at));
for k = 1:numel(at)
    item = tavotto_rx.withText(struct('at', at(k)), bag, labels{k}, cb.TickLabelInterpreter);
    item.label = item.text;
    ticks{k} = rmfield(item, 'text');
end
out.ticks = ticks;
style = struct('size', size_, 'color', color, 'weight', 'normal', 'style', 'normal', 'family', family);
pixel = 72 / get(groot, 'ScreenPixelsPerInch');
if vertical
    style.anchor = rect(1) + rect(3) + pixel + 0.2 * size_ + ternary(tavotto_rx.unit() < 0.5, 1.25, 0.875);
    if any(isnan(tavotto_rx.metrics(family))), tavotto_rx.refuse(bag, 'colorbar labels in unmeasured font', family); end
else
    style.anchor = rect(2) + pixel - colorbarBaseline(bag, family, size_);
end
out.tick_text = style;
out.tick = struct('length', cb.TickLength * max(rect(3:4)), 'width', cb.LineWidth, 'color', color, 'direction', 'in');
out.title = NaN;
if ~isempty(cb.Label.String), out.title = axisTitle(bag, cb.Label, rect); end
out.border = NaN;
if strcmp(cb.Box, 'on'), out.border = tavotto_rx.line(cb.Color, cb.LineWidth, '-'); end
end

function d = colorbarBaseline(bag, family, size)
% 横排色条：色条底边到刻度文字基线（pt），R2025a 矢量导出实测
d = 0;
sizes = [6 7 7.2 8 8.1 9 9.9 10 10.8 11 12 12.6 14 14.4 16 16.2 18];
fine = tavotto_rx.unit() < 0.5;
switch lower(family)
    case {'arial', 'helvetica'}
        if fine, v = [9.59 10.54 10.96 11.87 11.89 12.82 13.75 13.77 14.68 15.09 16.04 16.54 18.32 18.77 20.59 20.63 22.87];
        else, v = [8.91 9.86 9.90 10.81 10.83 11.76 12.69 12.71 13.62 13.66 15.36 15.48 17.26 18.09 19.91 19.95 21.81]; end
    case {'times new roman', 'times'}
        if fine, v = [9.59 10.54 10.58 11.49 11.51 12.82 13.75 13.77 14.30 14.72 16.04 16.54 17.94 18.40 20.22 20.63 22.49];
        else, v = [8.91 9.86 9.90 10.06 10.08 11.76 12.69 12.71 13.62 13.66 15.36 15.48 17.26 17.34 19.16 19.20 21.81]; end
    otherwise
        tavotto_rx.refuse(bag, 'colorbar labels in unmeasured font', family); return
end
k = find(abs(sizes - size) < 1e-6, 1);
if isempty(k), tavotto_rx.refuse(bag, 'colorbar labels in unmeasured size', sprintf('%g', size)); return, end
d = v(k);
end

function out = ternary(test, a, b)
if test, out = a; else, out = b; end
end
