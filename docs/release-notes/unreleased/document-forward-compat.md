## Opening a file from a newer version no longer drops its newer fields

An older version that opened a file saved by a newer version dropped any field it did not recognise the first time it autosaved, so the file lost data without a warning. Unknown fields are now kept as they are when you edit and save. A file that declares it depends on a feature this version does not have is not opened (and is never written to), the same way files from a newer format already behave.
