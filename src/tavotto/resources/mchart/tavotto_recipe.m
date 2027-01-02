function recipe = tavotto_recipe(fig, outfile, varargin)
%TAVOTTO_RECIPE  把一张图窗写成图形配方（docs/figure-recipe-contract.md）。
%   tavotto_recipe(gcf, 'recipe.json')
%   不改用户脚本；为量版面会临时改坐标区的属性，返回前还原。
%
%   初稿：一次都没有运行过。没有任何版本被逐张对过图，所以默认写 unsupported: release；
%   开发比对时传 'Draft', true 才继续。第一批只认单个直角坐标区里的 plot / errorbar / bar /
%   scatter / text、线性与对数轴、图例，其余一律拒绝。
%
%   分文件：tavotto_recipe_axes（坐标区）、tavotto_recipe_marks（系列）、tavotto_recipe_legend（图例）、
%   tavotto_rx（公共换算与拒绝清单）。
opts = struct('Draft', false, 'Page', []);
for k = 1:2:numel(varargin)
    opts.(varargin{k}) = varargin{k + 1};
end
verified = {};   % 逐张对过图的版本，例如 {'2025b'}

bag = containers.Map();   % 句柄对象：各文件往里记拒绝项
recipe = struct();
recipe.schema = 'tavotto.figure-recipe/1';
recipe.source = struct('kind', 'matlab', 'version', version('-release'), 'platform', computer('arch'));
recipe.size = [1 1];
recipe.background = NaN;       % NaN 经 jsonencode 写成 null
recipe.background_line = NaN;
recipe.font = struct('family', 'Arial');
recipe.panels = {};
recipe.marks = {};
recipe.guides = {};
recipe.texts = {};

if ~opts.Draft && ~any(strcmp(version('-release'), verified))
    tavotto_rx.refuse(bag, 'release', version('-release'));
else
    try
        recipe = build(fig, recipe, bag, opts.Page);
    catch err
        tavotto_rx.refuse(bag, 'extractor error', [err.identifier ': ' err.message]);
    end
end
if ispc && tavotto_rx.cjk(jsonencode({recipe.panels, recipe.marks, recipe.guides, recipe.texts}))
    recipe.font.fallback = {'SimSun'};   % 西文字体缺的字在 Windows 上落到宋体
end
if contains(jsonencode({recipe.panels, recipe.marks, recipe.guides, recipe.texts}), '"math":')
    % 实测（100% 与 200%）：上下标字号逐层 0.8 倍，基线每层移开正文字号的 0.5 倍
    recipe.font.script = struct('size', 0.8, 'shift', 0.5);
    if ~isempty(regexp(jsonencode({recipe.panels, recipe.marks, recipe.guides, recipe.texts}), '\$\\\\[a-zA-Z]+\$', 'once'))
        recipe.font.symbols = 'cm';
    end
end
recipe.unsupported = tavotto_rx.items(bag);

fid = fopen(outfile, 'w', 'n', 'UTF-8');
assert(fid >= 0, 'tavotto:write', '写不了输出文件');
closer = onCleanup(@() fclose(fid));
fwrite(fid, jsonencode(recipe), 'char');
end

function recipe = build(fig, recipe, bag, page)
assert(isscalar(fig) && isgraphics(fig, 'figure'), 'tavotto:figure', '需要一个图窗句柄');
oldUnits = fig.Units;
restore = onCleanup(@() set(fig, 'Units', oldUnits));
fig.Units = 'points';
drawnow;
recipe.size = fig.Position(3:4);
% 窗口尺寸不是整数像素时 Position 读回的是取整后的值（339.5），导出页面却是要求的 340：
% 以导出页面为准，绘图框与图例按同一比例放回去
stretch = [1 1];
if ~isempty(page)
    recipe.window_size = recipe.size;   % 差多少算数由建文档那一侧判（mchart/build.py）
    stretch = page ./ recipe.size;
    recipe.size = page;
end
recipe.background = tavotto_rx.color(fig.Color, 1);

axesList = gobjects(0);
legends = gobjects(0);
headings = {};   % 整页的总标题与总轴标题：属于图窗或版面，不属于哪个坐标区
kids = allchild(fig);
for k = 1:numel(kids)
    h = kids(k);
    switch class(h)
        case 'matlab.graphics.axis.Axes'
            axesList(end + 1) = h; %#ok<AGROW>
        case 'matlab.graphics.illustration.Legend'
            if strcmp(h.Visible, 'on'), legends(end + 1) = h; end %#ok<AGROW>
        case 'matlab.graphics.illustration.ColorBar'
            % 由所属坐标区写（见下）
        case 'matlab.graphics.layout.TiledChartLayout'
            if ~isempty(h.Subtitle.String), tavotto_rx.refuse(bag, 'layout title', 'Subtitle'); end
            for name = {'Title', 'XLabel', 'YLabel'}
                headings = heading(bag, h.(name{1}), headings, ['tiledlayout.' name{1}]);
            end
            inner = allchild(h);
            for i = 1:numel(inner)
                switch class(inner(i))
                    case 'matlab.graphics.axis.Axes'
                        axesList(end + 1) = inner(i); %#ok<AGROW>
                    case 'matlab.graphics.illustration.Legend'
                        if strcmp(inner(i).Visible, 'on'), legends(end + 1) = inner(i); end %#ok<AGROW>
                    case 'matlab.graphics.illustration.ColorBar'
                    case 'matlab.graphics.layout.Text'
                        % 版面自己的总标题与总轴标题，上面按属性读过
                        if ~isempty(inner(i).String) && ~any(arrayfun(@(n) isequal(inner(i), h.(n{1})), ...
                                {'Title', 'XLabel', 'YLabel'})), tavotto_rx.refuse(bag, 'layout title'); end
                    otherwise
                        tavotto_rx.refuse(bag, 'layout child', class(inner(i)));
                end
            end
        case 'matlab.graphics.illustration.subplot.Text'   % sgtitle
            headings = heading(bag, h, headings, 'sgtitle');
        case 'matlab.graphics.shape.internal.AnnotationPane'
            if ~isempty(allchild(h)), tavotto_rx.refuse(bag, 'annotation'); end
        case {'matlab.ui.container.Menu', 'matlab.ui.container.Toolbar', 'matlab.ui.container.ContextMenu'}
            % 图窗自带的菜单与工具栏，不画进图里
        case 'matlab.graphics.chart.PieChart'
            tavotto_rx.refuse(bag, '饼图');
            return
        otherwise
            tavotto_rx.refuse(bag, 'figure child', class(h));
    end
end
if isempty(axesList)
    tavotto_rx.refuse(bag, 'axes count', '0');
    return
end
axesList = flip(axesList);   % allchild 从新到旧
for k = 1:numel(legends)
    if ~any(arrayfun(@(a) isequal(a.Legend, legends(k)), axesList))
        tavotto_rx.refuse(bag, 'legend without axes');
        return
    end
end
several = numel(axesList) > 1 || any(arrayfun(@(a) numel(a.YAxis) == 2, axesList));
% 读一个子图要临时改它，带总标题的版面会跟着重排：位置先一次读完
spots = arrayfun(@(a) tavotto_rx.drawn(a), axesList, 'UniformOutput', false);
% 坐标区小或多时 MATLAB 自动缩小字号（subplot 四格是 9），坐标区单位一改就弹回 10。
% 全部先按当前值固定住，读完放回自动
auto = axesList(arrayfun(@(a) strcmp(a.FontSizeMode, 'auto'), axesList));
sizes = arrayfun(@(a) a.FontSize, auto, 'UniformOutput', false);
restoreFonts = onCleanup(@() set(auto(isvalid(auto)), 'FontSizeMode', 'auto'));
for k = 1:numel(auto)
    % 设坐标区字号会连带改掉标题与轴标题，单独设过的要放回去
    rulers = auto(k).YAxis;   % yyaxis 有两根
    heads = [auto(k).Title, auto(k).Subtitle, auto(k).XLabel, rulers.Label];
    heads = heads(strcmp({heads.FontSizeMode}, 'manual'));
    own = {heads.FontSize};
    % 刻度文字单独设过字号的那根轴也一样：改了它，自动刻度的疏密都会变
    lines = [{auto(k).XAxis}, num2cell(rulers(:)')];
    fonts = cellfun(@(r) r.FontSize, lines);
    auto(k).FontSize = sizes{k};
    for j = find(fonts ~= sizes{k}), lines{j}.FontSize = fonts(j); end
    for j = 1:numel(heads), heads(j).FontSize = own{j}; end
end
rects = zeros(0, 4);
for k = 1:numel(axesList)
    ax = axesList(k);
    % pie() 画的是色块加隐藏的坐标区：只报一条
    if strcmp(ax.Visible, 'off') && ~isempty(findobj(ax, 'Type', 'patch'))
        tavotto_rx.refuse(bag, '饼图');
        return
    end
    % yyaxis 的坐标区按左、右各读一遍，写成共用横轴的两个子图
    sides = {''};
    if numel(ax.YAxis) == 2
        sides = {'left', 'right'};
        active = ax.YAxisLocation;
        restoreSide = onCleanup(@() yyaxis(ax, active)); %#ok<NASGU>
    end
    marks = {}; texts = {}; series = []; minorMarks = {}; owner = []; minorOwner = []; textOwner = [];
    ids = cell(1, numel(sides));
    for s = 1:numel(sides)
        if ~isempty(sides{s}), yyaxis(ax, sides{s}); end
        [panel, view] = tavotto_recipe_axes(fig, ax, bag, stretch, spots{k});
        if isempty(panel), return, end
        panel.source = find(findall(fig, 'Type', 'axes') == ax);   % 存回时按同一次查找认它
        if s == 1
            % 叠在一起的坐标区（plotyy、内嵌小图）谁盖谁还没核过
            r = panel.rect;
            if any(min(rects(:, 1) + rects(:, 3), r(1) + r(3)) - max(rects(:, 1), r(1)) > 0.5 & ...
                    min(rects(:, 2) + rects(:, 4), r(2) + r(4)) - max(rects(:, 2), r(2)) > 0.5)
                tavotto_rx.refuse(bag, 'overlapping axes');
                return
            end
            rects(end + 1, :) = r; %#ok<AGROW>
        end
        if k == 1 && s == 1, recipe.font.family = view.family; end
        [more, words, group, small] = tavotto_recipe_marks(ax, view, bag);
        for i = 1:numel(group), group(i).marks = group(i).marks + numel(marks); end
        words = [view.texts, words]; %#ok<AGROW>
        marks = [marks, more]; texts = [texts, words]; minorMarks = [minorMarks, small]; %#ok<AGROW>
        series = [series, group]; %#ok<AGROW>
        owner = [owner, repmat(s, 1, numel(more))]; %#ok<AGROW>
        textOwner = [textOwner, repmat(s, 1, numel(words))]; %#ok<AGROW>
        minorOwner = [minorOwner, repmat(s, 1, numel(small))]; %#ok<AGROW>
        ids{s} = sprintf('p%d', numel(recipe.panels) + 1);
        if several, panel.id = ids{s}; end
        recipe.panels{end + 1} = panel;
    end
    view.page = recipe.size;
    guide = [];
    if ~isempty(ax.Legend) && strcmp(ax.Legend.Visible, 'on')
        [guide, marks] = tavotto_recipe_legend(ax.Legend, series, marks, view, bag, stretch);
    else   % 没有图例时系列名不画出来，照样记下；公式写法的留空
        for i = 1:numel(series)
            if ~isprop(series(i).handle, 'DisplayName'), continue, end
            name = char(series(i).handle.DisplayName);
            if isempty(name) || ~isempty(regexp(name, '[\\^_{}$]', 'once')), continue, end
            for j = series(i).marks, marks{j}.label = name; end
        end
    end
    marks = [marks, minorMarks];
    owner = [owner, minorOwner]; %#ok<AGROW>
    mapped = false;
    for i = 1:numel(marks)
        if isfield(marks{i}, 'scale') && strcmp(marks{i}.scale, 'c')
            marks{i}.scale = sprintf('c%d', k);
            mapped = true;
        end
    end
    if ~isempty(view.colorbar)   % 双纵轴的两侧共用一份色阶与色条
        if ~mapped, tavotto_rx.refuse(bag, 'colorbar without an image'); end
        view.colorbar.scale = sprintf('c%d', k);
        recipe.guides{end + 1} = view.colorbar;
    end
    if several
        for i = 1:numel(marks)
            marks{i}.panel = ids{owner(i)};
            marks{i}.id = sprintf('%s@%s', marks{i}.id, marks{i}.panel);
        end
        for i = 1:numel(texts), texts{i}.panel = ids{textOwner(i)}; end
    end
    recipe.marks = [recipe.marks, marks];
    recipe.texts = [recipe.texts, texts];
    if ~isempty(guide)
        if several, guide.panel = ids{end}; end   % 图例盖在两侧的数据之上
        recipe.guides{end + 1} = guide;
    end
end
recipe.texts = [recipe.texts, headings];
end

function list = heading(bag, h, list, source)
% 版面级文字只记内容与样式，落点由建文档那一侧从导出页上读
if isempty(h.String) || strcmp(h.Visible, 'off'), return, end
if isprop(h, 'BackgroundColor') && ~strcmp(h.BackgroundColor, 'none') || ...
        isprop(h, 'EdgeColor') && ~strcmp(h.EdgeColor, 'none')
    tavotto_rx.refuse(bag, 'title decoration');
end
item = tavotto_rx.textStyle(h, tavotto_rx.family(bag, h.FontName));
item = tavotto_rx.withText(item, bag, h.String, h.Interpreter);
item.role = 'title';
item.source = source;
item.rotation = 0;
if isprop(h, 'Rotation'), item.rotation = h.Rotation; end
list{end + 1} = item;
end
