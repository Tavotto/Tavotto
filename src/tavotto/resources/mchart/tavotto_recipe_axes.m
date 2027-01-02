function [panel, view] = tavotto_recipe_axes(fig, ax, bag, stretch, spot)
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
plain = @(r) isa(r, 'matlab.graphics.axis.decorator.NumericRuler') || isa(r, 'matlab.graphics.axis.decorator.CategoricalRuler') || ~isempty(tavotto_rx.timeUnit(r));
% yyaxis：两根纵轴共用一个坐标区，YLim / YTick / YLabel 等都是当前一侧的；调用前已切到要读的一侧
pair = numel(ax.YAxis) == 2;
right = pair && strcmp(ax.YAxisLocation, 'right');
rulers = {ax.XAxis, ax.YAxis(1 + right)};
if ~plain(rulers{1}) || ~plain(rulers{2})
    for r = rulers
        if ~plain(r{1}), tavotto_rx.refuse(bag, 'axis type', class(r{1})); end
    end
    return
end
if pair && hidden, tavotto_rx.refuse(bag, 'yyaxis layout'); return, end

rect = spot .* [stretch stretch];
rect = plotBox(ax, rect);
% 色条落点要在下面改版面量刻度之前读：改过坐标区位置后色条会挪一个像素
barRect = [];
if isprop(ax, 'Colorbar') && ~isempty(ax.Colorbar), barRect = tavotto_rx.drawn(ax.Colorbar) .* [stretch stretch]; end
family = tavotto_rx.family(bag, ax.FontName);
box = strcmp(ax.Box, 'on');
if box && ~pair && ~isequal(ax.XColor, ax.YColor)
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
view.pair = '';
if pair, view.pair = ax.YAxisLocation; end

names = {'x', 'y'};
minor = cell(1, 2);
axisSpec = cell(1, 2);
for d = 1:2
    U = upper(names{d});
    ruler = rulers{d};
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
        if isdatetime(lim) && ~isempty(lim.TimeZone), tavotto_rx.refuse(bag, 'time zone', U); return, end
        lim = tavotto_rx.plain(lim, ruler);
    end
    islog = strcmp(ax.([U 'Scale']), 'log');
    dirRev = strcmp(ax.([U 'Dir']), 'reverse');
    color = ax.([U 'Color']);
    if ischar(color), tavotto_rx.refuse(bag, 'hidden axis', U); return, end
    if ~hidden, expect(bag, ruler, 'Visible', 'on'); end
    if d == 1, side = ax.XAxisLocation; defaultSide = 'bottom'; else, side = ax.YAxisLocation; defaultSide = 'left'; end
    if strcmp(side, 'origin'), tavotto_rx.refuse(bag, 'axis at origin', U); return, end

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
    at = tavotto_rx.plain(at, ruler);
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
        values = tavotto_rx.plain(ruler.MinorTickValues, ruler);
        minor{d} = values(values >= lim(1) & values <= lim(2));
    end
    % 刻度与文字都是 MATLAB 自动取的数值轴：打开后改了范围可以换自动刻度
    spec.auto = ~named && strcmp(ax.([U 'TickMode']), 'auto') && strcmp(ax.([U 'TickLabelMode']), 'auto') ...
        && isa(ruler, 'matlab.graphics.axis.decorator.NumericRuler') && any(strcmp(ruler.TickLabelFormat, {'%g', ''}));
    spec.unit = tavotto_rx.timeUnit(ruler);
    spec.categories = named;   % 类别轴的范围与刻度在 MATLAB 里只能写类别名
    if ~isempty(spec.unit), spec.format = ruler.TickLabelFormat; end
    spec.side = side;
    spec.show_labels = show;
    line = tavotto_rx.line(color, ax.LineWidth, '-');
    if box && ~pair, spec.line = NaN; else, spec.line = line; end
    spec.tick = struct('length', tickLength, 'width', ax.LineWidth, 'color', line.color, 'direction', ax.TickDir, 'cap', 'square');   % 矢量导出里刻度线是方头
    if show
        ink = line.color;
        if isprop(ruler, 'TickLabelColor') && ~ischar(ruler.TickLabelColor), ink = tavotto_rx.color(ruler.TickLabelColor, 1); end   % 单独设过的
        style = struct('size', ruler.FontSize, 'color', ink, 'weight', ax.FontWeight, ...
            'style', ax.FontAngle, 'family', family, 'rotation', 0, 'pad', pads(d));
        if d == 1
            style.ha = 'center';
            style.va = 'baseline';   % 落点由打开时的自动标定从导出页量
            formula = cellfun(@(t) isfield(t, 'math'), ticks);
            if any(formula) && ~all(formula), tavotto_rx.refuse(bag, 'mixed formula tick labels'); end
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
        values = tavotto_rx.plain(ruler.MinorTickValues, ruler);
        spec.minor = num2cell(values(values >= lim(1) & values <= lim(2)));
    end
    if pair && d == 2   % 横网格只有左轴的一套，没另设颜色时跟左轴的颜色
        for name = {'grid', 'minor_grid'}
            if right, spec.(name{1}) = NaN; end
        end
        if right, spec.minor = {}; end
        if ~right && isstruct(spec.grid) && strcmp(ax.GridColorMode, 'auto')
            spec.grid = gridStyle(bag, ax, U, rect, '', ax.GridLineStyle, color, ax.GridAlpha);
        end
        if ~right && isstruct(spec.minor_grid) && strcmp(ax.MinorGridColorMode, 'auto')
            spec.minor_grid = gridStyle(bag, ax, U, rect, 'Minor', ax.MinorGridLineStyle, color, ax.MinorGridAlpha);
        end
    end
    spec.title = axisTitle(bag, ax.([U 'Label']), rect);
    % 还没有文字的轴标题：样式先记下，在图上补写文字时用
    if isempty(ax.([U 'Label']).String), spec.blank_title = tavotto_rx.textStyle(ax.([U 'Label']), ''); end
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
if right, minor{1} = []; end   % 横轴跟着左侧那一份走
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
opposite = struct('bottom', 'top', 'top', 'bottom', 'left', 'right', 'right', 'left');
if pair
    panel.pair = view.pair;
    if box, panel.x2 = mirrored(axisSpec{1}, opposite.(axisSpec{1}.side)); end
elseif box
    panel.border = tavotto_rx.line(ax.XColor, ax.LineWidth, '-');
    % Box on：对边也有刻度线、没有文字（待实测）
    panel.x2 = mirrored(axisSpec{1}, opposite.(axisSpec{1}.side));
    panel.y2 = mirrored(axisSpec{2}, opposite.(axisSpec{2}.side));
end
panel.strips = {};
% 面板不裁（裁剪开着引擎会把边框线宽减半）；超出范围的曲线在系列上单独裁
panel.clip = false;
panel.ontop = ~hidden && top && (strcmp(ax.XGrid, 'on') || strcmp(ax.YGrid, 'on'));
% 默认框与刻度线垫在数据之下
panel.frame_below = ~top && ~tavotto_rx.rulerOnTop(ax, bag);

for d = 1 + right:2   % 双纵轴的横轴随左侧那一份
    ruler = rulers{d};
    dated = ~isempty(axisSpec{d}.unit);   % 日期轴末端的年份、时长轴末端的单位，与倍数同一处
    if dated || isa(ruler, 'matlab.graphics.axis.decorator.NumericRuler') && ruler.Exponent ~= 0
        item = multiplier(bag, rulers, upper(names{d}), rect, axisSpec);
        if ~isempty(item), panel.(names{d}).multiplier = item; end
    end
end
if right, return, end   % 标题与左侧同属一个坐标区，已随左侧记下
if ~isempty(ax.Title.String)
    title = axisTitle(bag, ax.Title, rect);
    title.role = 'title';
    view.texts = {title};
end
if ~isempty(ax.Subtitle.String)
    title = axisTitle(bag, ax.Subtitle, rect);
    title.role = 'title';
    title.source = 'Subtitle';
    if ~isfield(view, 'texts'), view.texts = {}; end
    view.texts{end + 1} = title;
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
end

function out = multiplier(bag, rulers, U, rect, specs)
% 刻度的公共倍数（×10^n），交给建图端的刻度格式器。没有公开接口给它的落点：读未公开的 SecondaryLabel（R2025a 实测），
% 版式与带上标的文字一样。只核过 x 轴（下方右上对齐、上方右下对齐）与左、右两侧 y 轴（都是左下对齐；x 轴在上方时挪到下端，左上对齐）；反向轴只是换到另一头。
out = [];
ruler = rulers{1 + (U == 'Y')};
try
    h = ruler.SecondaryLabel;
    shown = strcmp(h.Visible, 'on') && ~isempty(strjoin(cellstr(h.String), ''));
    if ~shown, return, end
    p = h.Position;
    units = h.Units;
    align = [h.HorizontalAlignment ' ' h.VerticalAlignment];
catch
    tavotto_rx.refuse(bag, 'axis exponent', U); return
end
tavotto_rx.internal(bag);
want = {'left', 'bottom'};
if U == 'X', want{1} = 'right'; end
hang = (U == 'X') ~= strcmp(specs{1}.side, 'top');   % 文字的上沿挨着落点
if hang, want{2} = 'top'; end
want = strjoin(want);
m = tavotto_rx.metrics(tavotto_rx.family(bag, h.FontName));
if ~strcmp(units, 'data') || ~strcmp(align, want) || h.Rotation ~= 0 || any(isnan(m)) || ...
        numel(cellstr(h.String)) ~= 1
    tavotto_rx.refuse(bag, 'axis exponent', U); return
end
at = zeros(1, 2);
for d = 1:2
    lim = specs{d}.limits;   % 反向轴的两端已经对调，按画面方向取比例即可
    v = tavotto_rx.plain(p(d), rulers{d});
    if strcmp(specs{d}.scale, 'log'), lim = log10(lim); v = log10(v); end
    at(d) = rect(d) + (v - lim(1)) / (lim(2) - lim(1)) * rect(d + 2);
end
out = tavotto_rx.textStyle(h, tavotto_rx.family(bag, h.FontName));
[sup, sub] = tavotto_rx.scriptExtra(h, m(1), m(2), out.size);
% 倍数只对「标签 = 数值 ÷ 10^n」成立；手写的刻度文字配不上
spec = specs{1 + (U == 'Y')};
if isempty(spec.unit), out.exponent = double(ruler.Exponent); ticks = spec.ticks; else, ticks = {}; end
for k = 1:numel(ticks)
    value = str2double(strrep(ticks{k}.label, char(8722), '-'));
    if ~(abs(value * 10 ^ out.exponent - ticks{k}.at) <= 1e-6 * max(abs(ticks{k}.at), 10 ^ out.exponent))
        tavotto_rx.refuse(bag, 'axis exponent', [U ' custom tick labels']); out = []; return
    end
end
out.x = at(1);
if U == 'X'
    out.ha = 'right';
else
    out.ha = 'left';
end
if hang, out.y = at(2) - sup - m(1) * out.size; else, out.y = at(2) + m(2) * out.size + sub; end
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
    elseif ~strcmp(h.VerticalAlignment, 'bottom') && ~(h.Rotation == 90 && strcmp(h.VerticalAlignment, 'top'))
        % 右侧 y 轴标题（转 90 度、顶边朝绘图框）的落点由打开时的标定从导出页量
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
% 旋转的刻度文字（只接横轴）：锚点是基线末端（负角度是起点），绕它旋转；落点由打开时的自动
% 标定从导出页量，与字体、字号无关。
plain = ~any(cellfun(@(t) contains(t.label, newline), ticks));
if U ~= 'X' || abs(angle) > 90 || ~plain
    tavotto_rx.refuse(bag, 'rotated tick labels', sprintf('%s %g', U, angle)); return
end
style.rotation = angle;
style.va = 'baseline';
if angle > 0, style.ha = 'right'; else, style.ha = 'left'; end
end

function rect = plotBox(ax, rect)
% 固定纵横比（axis square / equal、daspect、pbaspect）：绘图框是 InnerPosition 里居中放得下的
% 最大矩形
if strcmp(ax.DataAspectRatioMode, 'manual')
    units = ax.DataAspectRatio;
    ratio = (diff(double(ruler2num(ax.XLim, ax.XAxis))) / units(1)) / (diff(double(ruler2num(ax.YLim, ax.YAxis))) / units(2));
elseif strcmp(ax.PlotBoxAspectRatioMode, 'manual')
    shape = ax.PlotBoxAspectRatio;
    ratio = shape(1) / shape(2);
else
    return
end
if ratio > rect(3) / rect(4), fitted = [rect(3), rect(3) / ratio]; else, fitted = [rect(4) * ratio, rect(4)]; end
rect = [rect(1:2) + (rect(3:4) - fitted) / 2, fitted];
end

function restoreLabels(ax, handles, strings, mode, value, outer, position)
for k = 1:numel(handles)
    handles(k).String = strings{k};
end
if strcmp(value, 'outerposition'), ax.OuterPosition = outer; else, ax.InnerPosition = position; end
ax.(mode) = value;
end

function out = colorbarGuide(bag, ax, cb, rect)
% 色条：绘图区外四边。刻度文字与标题的落点由建文档那一侧从导出页上量。
out = [];
switch cb.Location
    case 'eastoutside', vertical = true; side = 'right';
    case 'westoutside', vertical = true; side = 'left';
    case 'southoutside', vertical = false; side = 'bottom';
    case 'northoutside', vertical = false; side = 'top';
    otherwise, tavotto_rx.refuse(bag, 'colorbar location', cb.Location); return
end
if ~strcmp(cb.TickDirection, 'in'), tavotto_rx.refuse(bag, 'colorbar TickDirection', cb.TickDirection); return, end
if ~strcmp(cb.AxisLocation, 'out'), tavotto_rx.refuse(bag, 'colorbar AxisLocation', cb.AxisLocation); return, end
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
out.side = side;   % 刻度文字在色条的哪一侧
stops = cell(1, 256);
for k = 1:256, stops{k} = {(k - 1) / 255, tavotto_rx.color(map(k, :), 1)}; end
out.cmap = stops;
out.limits = cb.Limits;
out.scale_type = ax.ColorScale;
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
out.tick_text = style;
out.tick = struct('length', cb.TickLength * max(rect(3:4)), 'width', cb.LineWidth, 'color', color, 'direction', 'in');
if strcmp(ruler.MinorTick, 'on')
    small = double(ruler.MinorTickValues(:)');
    small = small(small >= cb.Limits(1) & small <= cb.Limits(2));
    out.minor = num2cell(small);   % 次刻度长是主刻度的一半（导出页实测）
end
out.title = NaN;
if ~isempty(cb.Label.String), out.title = axisTitle(bag, cb.Label, rect); end
out.border = NaN;
if strcmp(cb.Box, 'on'), out.border = tavotto_rx.line(cb.Color, cb.LineWidth, '-'); end
end

function out = ternary(test, a, b)
if test, out = a; else, out = b; end
end
