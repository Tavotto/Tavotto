function matlab_chart(script, outdir)
%MATLAB_CHART  在项目副本里跑一次用户脚本，给每个图窗写矢量导出页与提取结果。
%   matlab -batch "addpath('<本目录>'); matlab_chart('<副本里的脚本.m>','<输出目录>')"
%   脚本里的存图调用换成只记名字的同名函数（shims/），什么也不写。结果总写进 result.json。
if ~isfolder(outdir), mkdir(outdir); end
outdir = char(java.io.File(outdir).getCanonicalPath());
result = struct('release', version('-release'), 'platform', computer('arch'), ...
    'error', [], 'figures', {{}}, 'saved', {{}}, 'saves', {{}}, 'closed', false);
close all force
visible = get(groot, 'DefaultFigureVisible');
closing = get(groot, 'DefaultFigureCloseRequestFcn');
restore = onCleanup(@() reset_root(visible, closing));
set(groot, 'DefaultFigureVisible', 'off');
set(groot, 'DefaultFigureCloseRequestFcn', '');   % 脚本存完就 close 的图仍要读得到
setappdata(groot, 'matlab_chart_saved', {});
setappdata(groot, 'matlab_chart_calls', {});
setappdata(groot, 'matlab_chart_closed', false);
shims = fullfile(fileparts(mfilename('fullpath')), 'shims');
quiet = warning('off', 'MATLAB:dispatcher:nameConflict');
addpath(shims, '-begin');
try
    isolated(script);
catch err
    result.error = struct('identifier', err.identifier, 'message', err.message);
end
rmpath(shims);
warning(quiet);
result.saved = getappdata(groot, 'matlab_chart_saved');
result.saves = getappdata(groot, 'matlab_chart_calls');
result.closed = getappdata(groot, 'matlab_chart_closed');
if isempty(result.error)
    figs = findall(groot, 'Type', 'figure');
    [~, order] = sort([figs.Number]);
    for k = reshape(order, 1, [])
        result.figures{end + 1} = one(figs(k), numel(result.figures) + 1, outdir);
    end
end
fid = fopen(fullfile(outdir, 'result.json'), 'w', 'n', 'UTF-8');
assert(fid >= 0, 'tavotto:write', '写不了输出文件');
fwrite(fid, jsonencode(result), 'char');
fclose(fid);
end

function info = one(fig, index, outdir)
% R2025a 起图窗跟随系统的深浅外观，导出却按浅色：深色外观下读到的颜色会与导出页对不上
if isprop(fig, 'Theme') && strcmp(fig.ThemeMode, 'auto'), theme(fig, 'light'); end
name = sprintf('figure%d', index);
info = struct('index', index, 'name', name, 'title', '', 'custom_background', false, 'error', '', ...
    'number', 0, 'looks', tavotto_rx.looks(fig));
if ~isempty(fig.Number), info.number = fig.Number; end
heading = findall(fig, 'Type', 'axes');
if ~isempty(heading)
    info.title = char(strjoin(string(heading(end).Title.String), ' '));
end
info.custom_background = isprop(fig, 'ColorMode') && strcmp(fig.ColorMode, 'manual') ...
    && ~isequal(fig.Color, [1 1 1]);
try
    pdf = fullfile(outdir, [name '.pdf']);
    % 新进程的第一次导出，字号偶尔整体小 0.5 pt，第二次起稳定（R2025a，24 个进程里 15 个）：先空导一次。
    % 导出会把图窗撑高不到 1 pt 并重排子图：每次导出后恢复，导出页与随后读到的位置才是同一版
    drawnow;
    place = fig.Position;
    spots = {};
    for pass = 1:6
        watch = tavotto_rx.keepLayout(fig);
        exportgraphics(fig, pdf, 'ContentType', 'vector', 'Padding', 'figure');
        cellfun(@delete, watch);
        fig.Position = place;
        drawnow;
        last = spots;
        spots = arrayfun(@(a) tavotto_rx.place(a), findall(fig, 'Type', 'axes'), 'UniformOutput', false);
        if pass > 1 && isequal(spots, last), break, end
    end
    fid = fopen(pdf, 'r'); head = fread(fid, inf, '*char')'; fclose(fid);
    box = regexp(head, '/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)', 'tokens', 'once');
    % 图窗偶尔在导出之后才被系统改矮一条标题栏（macOS，机器忙时）：读到的就不是导出的那一版，恢复后重读
    for pass = 1:3
        tavotto_recipe(fig, fullfile(outdir, [name '.json']), 'Draft', true, 'Page', str2double(box));
        if all(abs(fig.Position(3:4) - place(3:4)) < 1), break, end
        fig.Position = place;
        drawnow;
    end
catch err
    info.error = [err.identifier ': ' err.message];
end
end

function isolated(tavotto_script__)
% 用户脚本在单独的工作区里跑：脚本里的 clear 动不到外面的变量
run(tavotto_script__);
end

function reset_root(visible, closing)
close all force
set(groot, 'DefaultFigureVisible', visible);
set(groot, 'DefaultFigureCloseRequestFcn', closing);
for name = {'matlab_chart_saved', 'matlab_chart_calls', 'matlab_chart_closed'}
    if isappdata(groot, name{1}), rmappdata(groot, name{1}); end
end
end
