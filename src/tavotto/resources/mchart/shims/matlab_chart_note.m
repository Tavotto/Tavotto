function matlab_chart_note(name, varargin)
% 记下一次存图：调用写在脚本哪一行、存的是哪张图、存到哪，存回副本时要用。
saved = getappdata(groot, 'matlab_chart_saved');
setappdata(groot, 'matlab_chart_saved', unique([saved, {name}]));
args = varargin;
fig = get(groot, 'CurrentFigure');
if ~isempty(args) && isscalar(args{1}) && ~ischar(args{1}) && ~isstring(args{1}) && isgraphics(args{1})
    fig = ancestor(args{1}, 'figure');
    args(1) = [];
elseif ~isempty(args) && strcmp(name, 'print')
    picked = regexp(string(args{1}), '^-f(\d+)$', 'tokens', 'once');
    if ~isempty(picked), fig = findall(groot, 'Type', 'figure', 'Number', str2double(picked)); end
end
number = 0;
if ~isempty(fig) && ~isempty(fig.Number), number = fig.Number; end
file = '';
for k = 1:numel(args)
    if (ischar(args{k}) || isstring(args{k})) && ~startsWith(args{k}, '-')
        file = char(args{k});
        break
    end
end
if ~isempty(file) && ~java.io.File(file).isAbsolute(), file = fullfile(pwd, file); end
% 最里面一层不是 tavotto_save 的就是用户写的那一行
stack = dbstack('-completenames');
stack = stack(3:end);
if ~isempty(stack) && strcmp(stack(1).name, 'tavotto_save'), stack(1) = []; end
line = 0; where = '';
if ~isempty(stack), line = stack(1).line; where = stack(1).file; end
% MATLAB 自己的代码也会存图（drawnow 时写工具栏图标），不是脚本存的
if startsWith(where, [matlabroot filesep]), return, end
calls = getappdata(groot, 'matlab_chart_calls');
calls{end + 1} = struct('name', name, 'figure', number, 'file', file, 'line', line, ...
    'script', where, 'looks', tavotto_rx.looks(fig));
setappdata(groot, 'matlab_chart_calls', calls);
end
