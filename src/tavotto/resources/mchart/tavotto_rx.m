classdef tavotto_rx
    %TAVOTTO_RX  配方提取的公共换算与拒绝清单。未运行过。
    methods (Static)
        function v = plain(v, ruler)
            % 坐标值换成普通数：分类 = 标尺位置，日期 = 1970-01-01 起的天数，时长 = 秒；标尺内部数（文字的
            % Position 一类）先还原成日期或时长
            if isnumeric(v) && any(strcmp(tavotto_rx.timeUnit(ruler), {'date', 'duration'})), v = num2ruler(v, ruler); end
            if iscategorical(v)
                v = ruler2num(v, ruler);
            elseif isdatetime(v)
                v = posixtime(v) / 86400;
            elseif isduration(v)
                v = seconds(v);
            end
        end

        function name = timeUnit(ruler)
            name = '';
            if isa(ruler, 'matlab.graphics.axis.decorator.DatetimeRuler'), name = 'date'; end
            if isa(ruler, 'matlab.graphics.axis.decorator.DurationRuler'), name = 'duration'; end
        end

        function refuse(bag, what, detail)
            if nargin < 3, detail = ''; end
            key = [what '|' detail];
            if ~isKey(bag, key)
                bag(key) = struct('what', what, 'detail', detail); %#ok<NASGU>
            end
        end

        function out = looks(fig)
            % 图里有哪些坐标区、各有哪些对象：存图那一刻与脚本跑完时不同，就不能按次序认对象
            out = '';
            if isempty(fig), return, end
            axesList = findall(fig, 'Type', 'axes');
            for i = 1:numel(axesList)
                kinds = arrayfun(@class, allchild(axesList(i)), 'UniformOutput', false);
                out = [out, strjoin(kinds(:)', ','), sprintf(';%d|', ~isempty(axesList(i).Legend))]; %#ok<AGROW>
            end
        end

        function out = items(bag)
            out = values(bag);
            if isempty(out), out = {}; end
        end

        function out = color(rgb, alpha)
            % RGB 三元组 → #RRGGBBAA；'none' → null（NaN）。别的写法由调用方先拒绝
            if ischar(rgb) || isstring(rgb)
                assert(strcmp(rgb, 'none'), 'tavotto:color', '无法识别的颜色：%s', char(rgb));
                out = NaN;
                return
            end
            assert(numel(rgb) == 3, 'tavotto:color', '颜色不是 RGB 三元组');
            out = sprintf('#%02X%02X%02X%02X', round(255 * [rgb(:); alpha]));
        end

        function out = line(rgb, width, style, alpha)
            if nargin < 4, alpha = 1; end
            assert(isfinite(width) && width > 0, 'tavotto:width', '线宽不是正数');
            out = struct('color', tavotto_rx.color(rgb, alpha), 'width', double(width), 'dash', NaN);
            if ~strcmp(style, '-'), out.dash = tavotto_rx.dash(style, double(width)); end
        end
        function yes = scripted(h)
            yes = strcmp(h.Interpreter, 'tex') && ~isempty(regexp(strjoin(cellstr(h.String)), '(?<!\\)[\^_]|\\[A-Za-z]', 'once'));
        end

        function [sup, sub] = scriptExtra(h, ascent, descent, size)
            % 带上下标时 MATLAB 的对齐框上沿 / 下沿各多出多少 pt：移开正文字号的 0.5 倍，脚本字按 0.8 倍缩小。
            % 实测 Arial 10 / 14 / 18 号、100% 与 200% 缩放一致
            text = strjoin(cellstr(h.String));
            sup = ~isempty(regexp(text, '(?<!\\)\^', 'once')) * size * (0.5 - 0.2 * ascent);
            sub = ~isempty(regexp(text, '(?<!\\)_', 'once')) * size * (0.5 - 0.2 * descent);
        end

        function m = metrics(family)
            % [上伸 下伸]，em；没量过给 NaN
            switch lower(family)
                case {'arial', 'helvetica'}, m = [0.905 0.212];
                case {'times new roman', 'times'}, m = [0.891 0.216];
                case {'courier new', 'courier'}, m = [0.833 0.300];
                otherwise, m = [NaN NaN];
            end
        end

        function yes = clearOfSides(ax)
            % 每个子对象的横向数据都离左右边界 8 pt 以上
            yes = false;
            if ~strcmp(ax.XScale, 'linear') || ~isnumeric(ax.XLim), return, end
            limits = ax.XLim;
            width = tavotto_rx.place(ax);
            pad = 8 / width(3) * diff(limits);
            kids = allchild(ax);
            for k = 1:numel(kids)
                h = kids(k);
                if ~strcmp(h.Visible, 'on') || isa(h, 'matlab.graphics.primitive.Text'), continue, end
                if ~isprop(h, 'XData') || ~isnumeric(h.XData) || isempty(h.XData), return, end
                if isa(h, 'matlab.graphics.chart.primitive.Bar') || isa(h, 'matlab.graphics.chart.primitive.ErrorBar'), return, end
                x = h.XData(:);
                if min(x) - limits(1) < pad || limits(2) - max(x) < pad, return, end
            end
            yes = true;
        end

        function r = place(h)
            % 对象在图窗里的落点 [左 下 宽 高]（pt），不改它的单位。像素与 pt 的比例是固定的
            % （不拿图窗的像素宽去除：非整数像素时它是取整过的）
            r = (getpixelposition(h, true) - [1 1 0 0]) * (72 / get(groot, 'ScreenPixelsPerInch'));
        end

        function yes = cjk(str)
            % U+2E80 起是中日韩文字与全角符号；℃ 在没有它的西文字体下也落到宋体
            yes = any(double(str) >= 11904 | double(str) == 8451);
        end

        function yes = rulerOnTop(ax, bag)
            % 框与刻度线压在数据之上的另一条路：fill / area / bar 在没有 hold on 时改的是
            % 标尺的 AxesLayer（未公开属性，R2025a 实测），坐标区的 Layer 仍是 'bottom'
            yes = false;
            tavotto_rx.internal(bag);
            try
                at = {ax.XAxis.AxesLayer, ax.YAxis(1).AxesLayer};
                % yyaxis 的两根纵轴各有各的层次：读右侧时只看右边那根
                if numel(ax.YAxis) == 2 && strcmp(ax.YAxisLocation, 'right'), at(:) = {ax.YAxis(2).AxesLayer}; end
            catch
                tavotto_rx.refuse(bag, 'ruler layer unreadable', '');
                return
            end
            if ~all(ismember(at, {'top', 'bottom'}))
                tavotto_rx.refuse(bag, 'ruler layer value', strjoin(cellfun(@char, at, 'UniformOutput', false), '/'));
                return
            end
            if ~strcmp(at{1}, at{2})
                % stem 只把 x 轴提到数据之上。配方只有整框一个开关：数据离左右两轴都够远时，
                % y 轴垫不垫在下面画出来一样
                if ~(strcmp(at{1}, 'top') && tavotto_rx.clearOfSides(ax))
                    tavotto_rx.refuse(bag, 'ruler layers differ', ''); return
                end
            end
            yes = strcmp(at{1}, 'top');
        end
        function internal(bag)
            % 未公开属性（AxesLayer、BarPeerID、AreaPeerID、NumericLimits）的含义只在这个版本上量过
            if ~strcmp(version('-release'), '2025a')
                tavotto_rx.refuse(bag, 'release for undocumented property', version('-release'));
            end
        end
        function u = unit()
            % 矢量导出按屏幕设备像素取整（虚线段长、图例留白）。一个设备像素 = u pt。
            % 只量过 96 与 192 dpi（100% / 200% 缩放）
            if ismac  % 导出页一个逻辑像素 = 1 pt；只量过 Retina（一个逻辑像素 = 两个设备像素）
                device = java.awt.GraphicsEnvironment.getLocalGraphicsEnvironment().getDefaultScreenDevice();
                scale = device.getDefaultConfiguration().getDefaultTransform().getScaleX();
                assert(scale == 2, 'tavotto:dpi', '屏幕缩放 %g%% 还没有量过', round(scale * 100));
                u = 0.5;
                return
            end
            dpi = java.awt.Toolkit.getDefaultToolkit().getScreenResolution();
            assert(any(dpi == [96 192]), 'tavotto:dpi', '屏幕缩放 %d%% 还没有量过', round(dpi / 0.96));
            u = 72 / dpi;
        end
        function d = dash(style, width)
            % R2025a 矢量导出实测：线宽满 2 个逻辑像素（Windows 1.5 pt，Mac 2 pt）时按
            % n = floor(线宽 / u) 个设备像素放大，更细的用固定像素段长。Windows 上 1.25 到 1.5 pt 没量过
            u = tavotto_rx.unit();
            at = find(strcmp({'--', ':', '-.'}, style), 1);
            assert(~isempty(at), 'tavotto:dash', '未知线型 %s', style);
            if width >= 1.5 + 0.5 * ismac
                n = floor(width / u + 1e-9);
                patterns = {[4 4] * n, [1 1] * n, [4 1 2 1] * n};
            else
                assert(ismac || width <= 1.25, 'tavotto:dash', '线宽 %g pt 的虚线段长还没有量过', width);
                patterns = {[10 6], [1 3], [8 3 2 3]};
            end
            d = patterns{at} * u;
        end
        function r = drawn(h)
            % 对象在导出页上的落点；没有另排过就是它现在的位置
            r = tavotto_rx.kept(h, 'place');
            if isempty(r), r = tavotto_rx.place(h); end
        end

        function watch = keepLayout(fig)
            % 自动排版的绘图框、色条和等高线标注在导出时按导出页另排，画完再还原
            watch = {};
            for h = findall(fig, 'Type', 'axes')'
                for part = tavotto_rx.parts(h), tavotto_rx.forget(part{1}, 'place'); end
                watch{end + 1} = addlistener(h, 'MarkedClean', @(s, ~) tavotto_rx.keepPlace(s)); %#ok<AGROW>
            end
            for h = findall(fig, 'Type', 'contour', 'ShowText', 'on')'
                tavotto_rx.forget(h, 'labels');
                watch{end + 1} = addlistener(h, 'MarkedClean', ...
                    @(s, ~) tavotto_rx.keep(s, 'labels', tavotto_rx.labels(s))); %#ok<AGROW>
            end
        end

        function out = parts(ax)
            out = [{ax}, num2cell(ax.Colorbar), num2cell(ax.Legend)];
        end

        function keepPlace(ax)
            for part = tavotto_rx.parts(ax), tavotto_rx.keep(part{1}, 'place', tavotto_rx.place(part{1})); end
        end

        function keep(h, name, value)
            % 只留最近两次
            seen = [getappdata(h, ['tavotto_' name]), {value}];
            setappdata(h, ['tavotto_' name], seen(max(1, end - 1):end));
        end

        function forget(h, name)
            if isappdata(h, ['tavotto_' name]), rmappdata(h, ['tavotto_' name]); end
        end

        function value = kept(h, name)
            % 导出中的最后一次重排是还原，它前面那次才是画上导出页的；只排过一次就是没有另排
            value = [];
            seen = getappdata(h, ['tavotto_' name]);
            if numel(seen) == 2, value = seen{1}; end
        end

        function out = labels(h)
            % 等高线上的数值此刻排在哪里，以及断开后各段线的两端
            out = struct('texts', {{}}, 'ends', {{}});
            for t = h.TextPrims(:)'
                out.texts{end + 1} = struct('at', double(t.VertexData(:)'), 'rotation', t.Rotation, ...
                    'text', char(t.String), 'interpreter', t.Interpreter, 'font', t.Font, ...
                    'centred', strcmp(t.HorizontalAlignment, 'center') && strcmp(t.VerticalAlignment, 'middle'), ...
                    'boxed', ~isempty(t.BackgroundColor) || ~isempty(t.EdgeColor));
            end
            for e = h.EdgePrims(:)'
                v = double(e.VertexData);
                s = double(e.StripData);
                for j = 1:numel(s) - 1
                    out.ends = [out.ends, {num2cell(v(1:2, s(j))'), num2cell(v(1:2, s(j + 1) - 1)')}];
                end
            end
        end

        function out = textStyle(h, family)
            % 文字样式；h 是带 FontName / FontSize / Color 的对象
            % 版面的总标题没有 FontUnits 属性，字号就是磅
            assert(~isprop(h, 'FontUnits') || strcmp(h.FontUnits, 'points'), 'tavotto:fontunits', 'FontUnits 不是 points');
            assert(isfinite(h.FontSize) && h.FontSize > 0, 'tavotto:fontsize', '字号不是正数');
            out = struct('size', h.FontSize, 'color', tavotto_rx.color(h.Color, 1), ...
                'weight', h.FontWeight, 'style', h.FontAngle, 'family', family, 'rotation', 0);
        end

        function out = family(bag, name)
            % Windows 上 MATLAB 把这几个名字画成系统字体（矢量导出里是 ArialMT），配方写实际用的那个，
            % 否则建图端找不到会换成别的字体
            if ispc
                aliases = {'Helvetica', 'Arial'; 'Times', 'Times New Roman'; 'Courier', 'Courier New'};
                at = find(strcmpi(aliases(:, 1), name), 1);
                if ~isempty(at), name = aliases{at, 2}; end
            end
            out = name;
            if ~any(strcmp(listfonts, name))
                tavotto_rx.refuse(bag, 'font not installed', name);
            end
        end

        function out = withText(out, bag, str, interpreter)
            % 把字符串写进 out.text（及需要时的 out.math）
            if iscell(str) || size(str, 1) > 1
                if numel(cellstr(str)) > 1
                    tavotto_rx.refuse(bag, 'multiline text');
                end
                str = cellstr(str);
                str = str{1};
            end
            str = char(str);
            out.text = str;
            switch interpreter
                case 'none'
                case 'tex'
                    [plain, math, ok] = tavotto_rx.tex(str);
                    if ~ok
                        tavotto_rx.refuse(bag, 'TeX markup', str);
                    end
                    out.text = plain;
                    if ~isempty(math), out.math = math; end
                otherwise
                    tavotto_rx.refuse(bag, 'text interpreter', interpreter);
            end
        end

        function [plain, math, ok] = tex(str)
            % 只认上下标（单字符或一层花括号，内容是字母数字与 + - . ,）与 \it \bf \rm（含花括号分组）。
            % 公式段与编辑框的规范写法一致：正体字母写成 \mathrm{…}，斜体 / 粗体整段 \mathit / \mathbf。
            % 反斜杠记号只认量过、MATLAB 用 cm 字体画的那些（配方带 font.symbols = "cm"）；
            % \circ 是宋体的全角 °；其余没量过，一律拒绝。直接键入的 µ、° 照常。
            plain = ''; math = ''; ok = true; hasScript = false;
            open = '';   % 紧挨着的上一段上下标是哪几种：一上一下要叠放，须并在同一段公式里
            face = ''; outer = {}; run = '';   % 当前字体、花括号外层的字体、当前字体下攒着的字
            i = 1; n = numel(str);
            while i <= n
                c = str(i);
                if c == '\' && any(strncmp(str(i + 1:end), {'it', 'bf', 'rm'}, 2))
                    next = str(i + 1:i + 2);
                    next = strrep(next, 'rm', '');
                    if ~isempty(face) && ~isempty(next) && ~strcmp(face, next), ok = false; return, end
                    math = [math tavotto_rx.faced(face, run)]; %#ok<AGROW>
                    run = ''; face = next; open = '';
                    i = i + 3;
                elseif c == '{'
                    outer{end + 1} = face; %#ok<AGROW>
                    open = '';
                    i = i + 1;
                elseif c == '}'
                    if isempty(outer), ok = false; return, end
                    math = [math tavotto_rx.faced(face, run)]; %#ok<AGROW>
                    run = ''; face = outer{end}; outer(end) = []; open = '';
                    i = i + 1;
                elseif c == '\'
                    [name, glyph] = tavotto_rx.token(str(i + 1:end));
                    if isempty(glyph) || ~isempty(face), ok = false; return, end
                    hasScript = true;
                    open = '';
                    plain = [plain glyph]; %#ok<AGROW>
                    math = [math '$\' name '$']; %#ok<AGROW>
                    i = i + 1 + numel(name);
                elseif c == '^' && ~isempty(regexp(str(i + 1:end), '^(\\circ|\{\\circ\})', 'once'))
                    % 上标里只认 \circ（度数的常见写法），单独或套一层花括号。
                    % 与下标叠放不认：宋体全角 ° 与随包字体的宽度差在叠放时算不清
                    if ~isempty(face) || ~isempty(open), ok = false; return, end
                    used = 1 + numel(regexp(str(i + 1:end), '^(\\circ|\{\\circ\})', 'match', 'once'));
                    hasScript = true;
                    plain = [plain char(176)]; %#ok<AGROW>
                    math = [math '$^{\circ}$']; %#ok<AGROW>
                    open = '^_';
                    i = i + used;
                elseif c == '^' || c == '_'
                    body = regexp(str(i + 1:end), '^\{[A-Za-z0-9+\-.,]*\}', 'match', 'once');
                    if isempty(body)
                        if i == n || isempty(regexp(str(i + 1), '[A-Za-z0-9]', 'once')), ok = false; return, end
                        inner = str(i + 1); used = 2;
                    else
                        inner = body(2:end - 1); used = 1 + numel(body);
                    end
                    hasScript = true;
                    math = [math tavotto_rx.faced(face, run)]; %#ok<AGROW>
                    if ~isempty(run), open = ''; run = ''; end
                    plain = [plain inner]; %#ok<AGROW>
                    if ~isempty(face)
                        inner = ['\math' face '{' inner '}'];
                    elseif any(isletter(inner))
                        inner = ['\mathrm{' inner '}'];
                    end
                    if isempty(open)
                        math = [math '$' c '{' inner '}$']; %#ok<AGROW>
                    elseif any(open == c) || numel(open) > 1
                        ok = false; return
                    else
                        math = [math(1:end - 1) c '{' inner '}$'];
                    end
                    open(end + 1) = c; %#ok<AGROW>
                    i = i + used;
                else
                    open = '';
                    plain = [plain c]; %#ok<AGROW>
                    if ~isempty(face)
                        if isempty(regexp(c, '[A-Za-z0-9+\-.,'' ()=/:]', 'once')), ok = false; return, end
                        hasScript = true;
                        run = [run c]; %#ok<AGROW>
                    elseif c == '$'
                        math = [math '\$']; %#ok<AGROW>
                    else
                        math = [math c]; %#ok<AGROW>
                    end
                    i = i + 1;
                end
            end
            ok = isempty(outer);
            math = [math tavotto_rx.faced(face, run)];
            if ~hasScript, math = ''; end
        end

        function math = faced(face, run)
            math = '';
            if ~isempty(run), math = ['$\math' face '{' run '}$']; end
        end

        function [name, glyph] = token(rest)
            % MATLAB 按认得的最长记号名切（`\muM` 是 µ 和 M）；切出来的不在量过的表里就返回空
            persistent known glyphs
            if isempty(known)
                glyphs = struct('alpha', 945, 'beta', 946, 'gamma', 947, 'delta', 948, 'epsilon', 1013, ...
                    'theta', 952, 'lambda', 955, 'mu', 956, 'pi', 960, 'rho', 961, 'sigma', 963, 'tau', 964, ...
                    'phi', 981, 'chi', 967, 'omega', 969, 'Gamma', 915, 'Delta', 916, 'Theta', 920, ...
                    'Lambda', 923, 'Pi', 928, 'Sigma', 931, 'Phi', 934, 'Omega', 937, 'times', 215, 'pm', 177, ...
                    'cdot', 183, 'leftarrow', 8592, 'rightarrow', 8594, 'leq', 8804, 'geq', 8805, ...
                    'approx', 8776, 'infty', 8734, 'partial', 8706, 'circ', 176, 'eta', 951, 'zeta', 950, ...
                    'iota', 953, 'kappa', 954, 'nu', 957, 'xi', 958, 'upsilon', 965, 'psi', 968, ...
                    'Xi', 926, 'Upsilon', 933, 'Psi', 936, ...
                    'propto', 8733);
                % sim 的字形随包字体里都没有，不认
                others = ['angle ast vartheta forall ' ...
                    'exists ni cong Re varsigma oplus cup equiv subseteq otimes cap in supset supseteq lceil ' ...
                    'subset neg surd varpi rangle int o clubsuit diamondsuit heartsuit spadesuit ' ...
                    'leftrightarrow Leftarrow uparrow Rightarrow downarrow bullet div neq aleph wp ' ...
                    'oslash nabla ldots prime mid sim copyright lfloor perp wedge vee langle rfloor rceil 0 ' ...
                    'bf it sl rm fontname fontsize color'];
                known = [fieldnames(glyphs)' strsplit(others, ' ')];
            end
            name = ''; glyph = '';
            for k = 1:numel(known)
                if strncmp(rest, known{k}, numel(known{k})) && numel(known{k}) > numel(name)
                    name = known{k};
                end
            end
            if isfield(glyphs, name), glyph = char(glyphs.(name)); end
        end
    end
end
