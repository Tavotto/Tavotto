function matlab_chart(script, outdir)
%MATLAB_CHART  在项目副本里跑一次用户脚本，给每个图窗写矢量导出页与提取结果。
%   matlab -batch "addpath('<本目录>'); matlab_chart('<副本里的脚本.m>','<输出目录>')"
%   脚本里的存图调用换成只记名字的同名函数（shims/），什么也不写。结果总写进 result.json。
if ~isfolder(outdir), mkdir(outdir); end
outdir = char(java.io.File(outdir).getCanonicalPath());
result = struct('release', version('-release'), 'platform', computer('arch'), ...
    'error', [], 'figures', {{}}, 'saved', {{}});
close all force
visible = get(groot, 'DefaultFigureVisible');
closing = get(groot, 'DefaultFigureCloseRequestFcn');
restore = onCleanup(@() reset_root(visible, closing));
set(groot, 'DefaultFigureVisible', 'off');
set(groot, 'DefaultFigureCloseRequestFcn', '');   % 脚本存完就 close 的图仍要读得到
setappdata(groot, 'matlab_chart_saved', {});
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
name = sprintf('figure%d', index);
info = struct('index', index, 'name', name, 'title', '', 'custom_background', false, 'error', '');
heading = findall(fig, 'Type', 'axes');
if ~isempty(heading)
    info.title = char(strjoin(string(heading(end).Title.String), ' '));
end
info.custom_background = isprop(fig, 'ColorMode') && strcmp(fig.ColorMode, 'manual') ...
    && ~isequal(fig.Color, [1 1 1]);
try
    pdf = fullfile(outdir, [name '.pdf']);
    exportgraphics(fig, pdf, 'ContentType', 'vector', 'Padding', 'figure');
    fid = fopen(pdf, 'r'); head = fread(fid, inf, '*char')'; fclose(fid);
    box = regexp(head, '/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)', 'tokens', 'once');
    tavotto_recipe(fig, fullfile(outdir, [name '.json']), 'Draft', true, 'Page', str2double(box));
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
if isappdata(groot, 'matlab_chart_saved'), rmappdata(groot, 'matlab_chart_saved'); end
end
