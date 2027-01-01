function varargout = close(varargin)
%CLOSE  打开脚本时的替身：图留着不关，只记下有图时关过。
if ~isempty(findall(groot, 'Type', 'figure')), setappdata(groot, 'matlab_chart_closed', true); end
varargout = cell(1, nargout);
if nargout, varargout{1} = 1; end
end
