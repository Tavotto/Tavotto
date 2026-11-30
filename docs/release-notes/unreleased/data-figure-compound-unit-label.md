## Data to Figure no longer mislabels compound units

A column named with a compound unit, such as `surface_area_m2_g` or `conductivity_S_m`, used to get an axis title that kept only the last part as the unit (`surface_area_m2 (g)`). The column name alone does not say which part is the numerator, so such names are now shown as written. Single-unit names such as `voltage_mV` are still shown as `voltage (mV)`. Two columns are still treated as sharing a unit only when their unit suffixes are written the same way, so a `mg_kg` column is not plotted on one axis with a `kg` or `mV` column.
