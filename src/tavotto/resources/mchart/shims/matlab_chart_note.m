function matlab_chart_note(name)
saved = getappdata(groot, 'matlab_chart_saved');
setappdata(groot, 'matlab_chart_saved', unique([saved, {name}]));
end
