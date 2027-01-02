function varargout = exportgraphics(varargin)
%EXPORTGRAPHICS  打开脚本时的替身：存图不写到任何地方，只记下调过。
matlab_chart_note('exportgraphics', varargin{:});
varargout = cell(1, nargout);
end
