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
    if any(abs(page - recipe.size) > 2)   % 厘米尺寸经整像素取整后差到 1.3 pt；画面另行逐图元核对
        tavotto_rx.refuse(bag, 'export page size', sprintf('%g x %g', page(1), page(2)));
    end
    stretch = page ./ recipe.size;
    recipe.size = page;
end
recipe.background = tavotto_rx.color(fig.Color, 1);

axesList = gobjects(0);
legends = gobjects(0);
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
            % 版面自带的总标题与总轴标题还没做
            for name = {'Title', 'Subtitle', 'XLabel', 'YLabel'}
                if ~isempty(h.(name{1}).String), tavotto_rx.refuse(bag, 'layout title', name{1}); end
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
                        if ~isempty(inner(i).String), tavotto_rx.refuse(bag, 'layout title'); end
                    otherwise
                        tavotto_rx.refuse(bag, 'layout child', class(inner(i)));
                end
            end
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
several = numel(axesList) > 1;
% 坐标区小或多时 MATLAB 自动缩小字号（subplot 四格是 9），坐标区单位一改就弹回 10。
% 全部先按当前值固定住，读完放回自动
auto = axesList(arrayfun(@(a) strcmp(a.FontSizeMode, 'auto'), axesList));
sizes = arrayfun(@(a) a.FontSize, auto, 'UniformOutput', false);
restoreFonts = onCleanup(@() set(auto(isvalid(auto)), 'FontSizeMode', 'auto'));
for k = 1:numel(auto), auto(k).FontSize = sizes{k}; end
rects = zeros(0, 4);
for k = 1:numel(axesList)
    ax = axesList(k);
    % pie() 画的是色块加隐藏的坐标区：只报一条
    if strcmp(ax.Visible, 'off') && ~isempty(findobj(ax, 'Type', 'patch'))
        tavotto_rx.refuse(bag, '饼图');
        return
    end
    [panel, view] = tavotto_recipe_axes(fig, ax, bag, stretch);
    if isempty(panel), return, end
    % 叠在一起的坐标区（plotyy、内嵌小图）谁盖谁还没核过
    r = panel.rect;
    if any(min(rects(:, 1) + rects(:, 3), r(1) + r(3)) - max(rects(:, 1), r(1)) > 0.5 & ...
            min(rects(:, 2) + rects(:, 4), r(2) + r(4)) - max(rects(:, 2), r(2)) > 0.5)
        tavotto_rx.refuse(bag, 'overlapping axes');
        return
    end
    rects(end + 1, :) = r; %#ok<AGROW>
    if k == 1, recipe.font.family = view.family; end
    [marks, texts, series, minorMarks] = tavotto_recipe_marks(ax, view, bag);
    view.page = recipe.size;
    guide = [];
    if ~isempty(ax.Legend) && strcmp(ax.Legend.Visible, 'on')
        [guide, marks] = tavotto_recipe_legend(ax.Legend, series, marks, view, bag, stretch);
    end
    marks = [marks, minorMarks];
    mapped = false;
    for i = 1:numel(marks)
        if isfield(marks{i}, 'scale') && strcmp(marks{i}.scale, 'c')
            marks{i}.scale = sprintf('c%d', k);
            mapped = true;
        end
    end
    if ~isempty(view.colorbar)
        if ~mapped, tavotto_rx.refuse(bag, 'colorbar without an image'); end
        view.colorbar.scale = sprintf('c%d', k);
        recipe.guides{end + 1} = view.colorbar;
    end
    texts = [view.texts, texts];
    if several
        panel.id = sprintf('p%d', k);
        for i = 1:numel(marks)
            marks{i}.panel = panel.id;
            marks{i}.id = sprintf('%s@%s', marks{i}.id, panel.id);
        end
        for i = 1:numel(texts), texts{i}.panel = panel.id; end
    end
    recipe.panels{end + 1} = panel;
    recipe.marks = [recipe.marks, marks];
    recipe.texts = [recipe.texts, texts];
    if ~isempty(guide), recipe.guides{end + 1} = guide; end
end
end
