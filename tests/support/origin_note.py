"""Native project controls for testing Origin note ownership and placement."""

import struct

from tavotto.engine import opju, originchart, originwrite


def with_note_anchor(raw, attachment, point):
    fields = {}
    originchart.import_page(
        raw, {"tavotto": "test", "matplotlib": "test", "numpy": "test"}, fields=fields
    )
    (start, end), _, _ = fields["text:note1", "pos_frac"]
    frame, stop = opju.record_frame(raw, start)
    header = bytearray(raw[start:end])
    originwrite._replace_sparse(header, 40, bytes([attachment]), allow_resize=True)
    originwrite._replace_sparse(header, 19, struct.pack("<2d", *point), allow_resize=True)
    return originwrite._assemble(
        raw, {(frame, stop): b"\x80" + originwrite._varbytes(len(header)) + header}
    )


def with_panel_notes(panels, iris):
    """Place the same Iris note in the first and third layers with different attachments."""
    (_, _, layers, stop), *_ = originchart.select_page(panels, None)
    changes = {}
    for index, donor in ((0, iris), (2, with_note_anchor(iris, 2, (7.0, 0.73)))):
        # Changing the data attachment may resize the donor's native text header.
        (_, _, [start], end), *_ = originchart.select_page(donor, None)
        source_locations = {}
        originchart._texts(donor, start, end, source_locations, {})
        (_, text_end), (header, _) = source_locations["Text"]
        note_start = opju.record_frame(donor, header)[0]
        assert donor[text_end : text_end + 4] == b"\n\0\0\0"
        target_locations = {}
        originchart._texts(
            panels, layers[index], (layers[1:] + [stop])[index], target_locations, {}
        )
        insert = opju.record_frame(panels, target_locations["YL"][1][0])[0]
        changes[insert, insert + 1] = donor[note_start : text_end + 4] + panels[insert : insert + 1]
    return originwrite._assemble(panels, changes)
