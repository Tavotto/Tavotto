"""The native box-result packet owns the bins used to display worksheet observations."""

import math
import statistics
import struct
from dataclasses import dataclass
from functools import lru_cache

from . import boxstats, opju
from .opju import OriginFormatError


def section(buf, pos):
    if pos + 4 > len(buf):
        raise OriginFormatError("Incomplete box statistics")
    length = struct.unpack_from("<I", buf, pos)[0]
    end = pos + 4 + length
    if end > len(buf):
        raise OriginFormatError("Invalid box statistics length")
    return buf[pos + 4 : end], end


def is_description(buf):
    """One box's descriptive statistics. Origin 2027 appends a zero double."""
    if len(buf) == 80 and not any(buf[72:]):
        opju.note_resaved_layout("box statistics")
        return True
    return len(buf) == 72


def _framed(data):
    return struct.pack("<I", len(data)) + data


@lru_cache(maxsize=128)
def _student_95(count):
    """Two-sided 95% Student critical value for the descriptive-statistics cache."""
    df = count - 1
    if df <= 0:
        raise OriginFormatError("Insufficient observations for the box summary")
    normalizer = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    # Integrate the smooth density on [0, t] with composite Simpson quadrature.
    # df=1 has the largest critical value (12.7062); all larger samples fit this bracket.
    low, high = 0.0, 13.0
    for _ in range(44):
        t = (low + high) / 2
        h = t / 256

        def density(i):
            return math.exp(-((df + 1) / 2) * math.log1p((i * h) ** 2 / df))

        area = (
            h
            * normalizer
            / 3
            * (
                1
                + density(256)
                + math.fsum((4 if i % 2 else 2) * density(i) for i in range(1, 256))
            )
        )
        if area < 0.475:
            low = t
        else:
            high = t
    return (low + high) / 2


@dataclass
class Results:
    frame: int
    end: int
    root: memoryview
    container: memoryview
    histogram: memoryview
    stats_at: int
    stats: memoryview
    # A drawn histogram keeps the range saved in its graph settings.
    fixed_bins: bool = False

    @classmethod
    def read(cls, block, frame, end):
        root, consumed = section(block, 0)
        if consumed != len(block) or root[:8] != bytes.fromhex("7c111111 02000100"):
            raise OriginFormatError("Unknown box plot statistics")
        container, _ = section(root, 8)
        if container[:8] != bytes.fromhex("7a111111 03000100"):
            raise OriginFormatError("Unknown box plot container")
        histogram, p = section(container, 8)
        for _ in range(2):
            _, p = section(container, p)
        # Two range definitions and 16 bytes of flags precede the result section.
        stats_at = p + 16
        stats, _ = section(container, stats_at)
        if stats[:8] != bytes.fromhex("7b111111 03000100"):
            raise OriginFormatError("Unknown box statistics layout")
        return cls(frame, end, root, container, histogram, stats_at, stats)

    def _replace(self, histogram, stats):
        head = self.container[:8]
        between = self.container[12 + len(self.histogram) : self.stats_at]
        tail = self.container[self.stats_at + 4 + len(self.stats) :]
        container = b"".join((head, _framed(histogram), between, _framed(stats), tail))
        return self.replace_container(container)

    def replace_container(self, container):
        root = b"".join((self.root[:8], _framed(container), self.root[12 + len(self.container) :]))
        block = _framed(root)
        return {(self.frame, self.end): opju.encode_varint(len(block)) + block}

    def whisker_rule(self):
        """Read the evaluated box-range definitions, including the project's IQR multiplier."""
        pos = 12 + len(self.histogram)
        box, pos = section(self.container, pos)
        whisker, pos = section(self.container, pos)
        if self.container[pos : self.stats_at] != struct.pack("<4I", 1, 0, 1, 0):
            return None
        # The connected group stores selector 526 on its followers. Their stored
        # whiskers exclude the same observations outside the 1.5-IQR fences.
        if box == struct.pack("<IId", 1, 2, 1) and whisker in (
            struct.pack("<IId", 6, 0, 1.5),
            struct.pack("<IId", 6, 526, 1.5),
        ):
            return "iqr", 1.5
        if box == struct.pack("<IId", 1, 2, 1) and whisker == struct.pack("<IId", 2, 0, 1.5):
            return "percentile_5_95", 1.5
        if box == struct.pack("<IId", 0, 2, 1) and whisker == struct.pack("<IId", 2, 46, 1):
            # The split interval has no box. Its two active box edges both
            # sit on the mean, with the separate whisker limits in slots 7/8.
            return "split_percentile_5_95", 1.5
        if box == struct.pack("<IId", 0, 2, 1) and whisker in (
            struct.pack("<IId", 4, 0, 1),
            struct.pack("<IId", 4, 526, 1),
        ):
            return "mean_sd", 1.5
        if box == struct.pack("<IId", 0, 2, 1) and whisker == struct.pack("<IId", 0, 0, 1):
            return "density_only", 1.5
        if box == struct.pack("<IId", 4, 2, 1) and whisker == struct.pack("<IId", 6, 0, 1.5):
            return "notched_iqr", 1.5
        # Origin resolves these two records as Box_R = 25%~75% and Box_W = Min~Max.
        if (box, whisker) in (
            (struct.pack("<IId", 1, 2, 1), struct.pack("<IId", 7, 0, 1.5)),
            (struct.pack("<IId", 2, 2, 1), struct.pack("<IId", 7, 0, 1.5)),
            (struct.pack("<IId", 1, 2, 1), struct.pack("<IId", 7, 0, 1)),
        ):
            return "min_max", 1.5
        return None

    def whisker_iqr(self):
        rule = self.whisker_rule()
        return rule[1] if rule and rule[0] == "iqr" else None

    def averaged_percentiles(self, observations):
        """An intact stored sample tests the interpolation rule; an old cache cannot vote."""
        description, pos = section(self.stats, 8)
        _, pos = section(self.stats, pos)
        values, pos = section(self.stats, pos)
        levels, _ = section(self.stats, pos)
        if (
            not is_description(description)
            or not len(values) == len(levels) == 88
            or len(observations) < 2
        ):
            return False
        count, low, high, total = struct.unpack_from("<Q3d", description)
        ordered = sorted(observations)
        if (count, low, high) != (len(ordered), ordered[0], ordered[-1]) or not math.isclose(
            math.fsum(ordered), total, rel_tol=1e-12, abs_tol=1e-12
        ):
            return None
        percentages = struct.unpack("<11d", levels)
        if percentages != (1, 2.5, 5, 10, 25, 50, 75, 90, 95, 97.5, 99):
            return False
        return all(
            math.isclose(boxstats.percentile(ordered, q), v, rel_tol=1e-12, abs_tol=1e-12)
            for q, (v,) in zip(percentages, struct.iter_unpack("<d", values), strict=True)
        )

    def _summary_sections(self, before, after, rule):
        """Rebuild every numeric result belonging to this range definition."""
        parts, pos = [], 8
        for _ in range(5):
            buf, pos = section(self.stats, pos)
            parts.append(buf)
        description, _, values, percentiles, bounds = parts
        if (
            not is_description(description)
            or len(bounds) != 104
            or len(values) != len(percentiles)
            or len(values) % 8
            or struct.unpack_from("<Q", description)[0] != len(before)
            or len(after) < 2
            or (
                rule[0] not in ("split_percentile_5_95", "mean_sd", "density_only")
                and any(not opju.is_missing(v) for v in struct.unpack_from("<2d", bounds, 72))
            )
        ):
            raise OriginFormatError("Unknown descriptive statistics or box ranges")
        ordered = sorted(after)
        whisker_range, factor = rule
        q1, median, q3, lower, upper = boxstats.five_numbers(
            ordered, None if whisker_range == "min_max" else factor
        )
        if whisker_range in ("percentile_5_95", "split_percentile_5_95", "density_only"):
            lower, upper = boxstats.percentile(ordered, 5), boxstats.percentile(ordered, 95)
        mean, sd = statistics.mean(ordered), statistics.stdev(ordered)
        if whisker_range == "mean_sd":
            lower, upper = mean - sd, mean + sd
        se = sd / math.sqrt(len(ordered))
        old_mean, _, old_se, old_lo, old_hi = struct.unpack_from("<5d", description, 32)
        old_critical = _student_95(len(before))
        if not all(
            math.isclose(
                observed, old_mean + sign * old_critical * old_se, rel_tol=1e-7, abs_tol=1e-10
            )
            for observed, sign in ((old_lo, -1), (old_hi, 1))
        ):
            raise OriginFormatError("Unsupported box confidence interval")
        critical = _student_95(len(ordered))
        lo, hi = mean - critical * se, mean + critical * se
        probabilities = [q for (q,) in struct.iter_unpack("<d", percentiles)]
        if not all(0 <= q <= 100 for q in probabilities):
            raise OriginFormatError("Unsupported percentile in box statistics")
        quantiles = [boxstats.percentile(ordered, q) for q in probabilities]
        desc = [ordered[0], ordered[-1], math.fsum(ordered), mean, sd, se, lo, hi]
        notch_low, notch_high = (
            boxstats.notch_limits(q1, median, q3, len(ordered))
            if whisker_range == "notched_iqr"
            else (q1, q3)
        )
        box_high, box_low = (
            (mean, mean)
            if whisker_range in ("split_percentile_5_95", "mean_sd", "density_only")
            else (q3, q1)
        )
        ranges = [lo, hi, notch_high, box_high, notch_low, box_low, median, upper, lower]
        outer = [q3 + 2 * factor * (q3 - q1), q1 - 2 * factor * (q3 - q1)]
        if not all(map(math.isfinite, desc + ranges + outer + quantiles)):
            raise OriginFormatError("Non-finite box statistics")
        summary = struct.pack("<Q8d", len(ordered), *desc) + bytes(description[72:])
        head = bytes(self.stats[:8]) + _framed(summary)
        extrema = (
            struct.pack("<2d", ordered[0], ordered[-1])
            if whisker_range == "density_only"
            else bytes(bounds[72:88])
        )
        ranges = struct.pack("<9d", *ranges) + extrema + struct.pack("<2d", *outer)
        middle = (
            _framed(struct.pack(f"<{len(quantiles)}d", *quantiles))
            + _framed(bytes(percentiles))
            + _framed(ranges)
            + self.stats[pos : pos + 4]
        )
        return head, middle

    @staticmethod
    def _check_density(counts, frequencies, densities, sample_size, step):
        # These two native series are relative frequency and probability density.
        # Only rewrite this representation when both original arrays agree with it.
        for count, (relative,), (density,) in zip(
            counts,
            struct.iter_unpack("<d", frequencies),
            struct.iter_unpack("<d", densities),
            strict=True,
        ):
            fraction = count / sample_size
            if not math.isclose(relative, fraction) or not math.isclose(density, fraction / step):
                raise OriginFormatError("Unsupported box histogram normalization")

    def check_profile_bins(self, values, *, density=False, allow_saved=False):
        saved = self.update_bins(values, values, inspect_only=True, check_density=density)
        if saved and not allow_saved:
            raise OriginFormatError("Stored profile bin counts differ from worksheet observations")
        return saved

    def grouped_counts(self, values):
        # This count plot paints its integer table. The two normalized tables
        # must independently agree with the actual group on the same grid.
        return self.update_bins(values, values, inspect_only=True, grouped=True)

    def update_bins(
        self,
        before,
        after,
        *,
        summary=False,
        inspect_only=False,
        check_density=False,
        grouped=False,
    ):
        if len(self.histogram) != 40:
            raise OriginFormatError("Unknown box histogram definition")
        low, high, step, count = struct.unpack_from("<3dI", self.histogram)
        if (
            not 0 < count <= opju.MAX_JSON_NODES
            or not all(map(math.isfinite, (low, high, step)))
            or not low < high
            or step <= 0
            or not math.isclose(high - low, count * step, rel_tol=1e-12)
        ):
            raise OriginFormatError("Unsupported box histogram intervals")
        _, counts_at = section(self.stats, 8)
        saved, counts_end = section(self.stats, counts_at)
        p = counts_end
        for _ in range(3):
            _, p = section(self.stats, p)
        if self.stats[p : p + 4] != struct.pack("<I", 2):
            raise OriginFormatError("Unknown box histogram frequency tables")
        freq_at = p + 4
        frequencies, p = section(self.stats, freq_at)
        densities, tail = section(self.stats, p)
        if len(saved) != 4 * count or not len(frequencies) == len(densities) == 8 * count:
            raise OriginFormatError("Invalid box histogram frequency table extents")

        def bin_index(value):
            index = (value - low) / step
            if not math.isfinite(index) or abs(index) > 2 * opju.MAX_JSON_NODES:
                raise OriginFormatError("Edited box histogram exceeds its bin budget")
            return boxstats.bin_index(value, low, step)

        # Earlier copies may already have edited worksheet values with stale bin
        # assignments. The native sample count establishes ownership of all rows.
        original = struct.unpack(f"<{count}I", saved)
        if sum(original) != len(before) or not after or (not summary and len(after) != len(before)):
            raise OriginFormatError("Box histogram does not cover the plotted observations")
        indices = [bin_index(value) for value in after]
        first, last = min(0, min(indices)), max(count, max(indices) + 1)
        size = last - first
        if size > opju.MAX_JSON_NODES:
            raise OriginFormatError("Edited box histogram exceeds its bin budget")
        bins = [0] * size
        for i in indices:
            bins[i - first] += 1
        if (grouped or self.fixed_bins) and (first or size != count):
            raise OriginFormatError("Histogram data fall outside its stored intervals")
        if grouped:
            self._check_density(bins, frequencies, densities, len(before), step)
        elif check_density or (not inspect_only and (first or tuple(bins) != original)):
            self._check_density(original, frequencies, densities, len(before), step)
        if inspect_only:
            return original if first or tuple(bins) != original else None
        head, middle = self.stats[:counts_at], self.stats[counts_end:freq_at]
        if summary:
            rule = self.whisker_rule()
            if rule is None:
                raise OriginFormatError("Unknown box summary definition")
            head, middle = self._summary_sections(before, after, rule)
        if first == 0 and tuple(bins) == original:
            if not summary:
                return {}
            stats = b"".join((head, self.stats[counts_at:counts_end], middle, self.stats[freq_at:]))
            return self._replace(self.histogram, stats)

        effective_low, effective_high = low + first * step, high + (last - count) * step
        if not math.isfinite(effective_low) or not math.isfinite(effective_high):
            raise OriginFormatError("Invalid expanded box histogram intervals")
        new_histogram = (
            struct.pack("<3dI", effective_low, effective_high, step, size) + self.histogram[28:]
        )
        stats = self.frequency_tables(head, middle, tail, bins, len(after), step)
        return self._replace(new_histogram, stats)

    def frequency_tables(self, head, middle, tail, bins, sample_size, step):
        size = len(bins)
        fractions = [v / sample_size for v in bins]
        return b"".join(
            (
                head,
                _framed(struct.pack(f"<{size}I", *bins)),
                middle,
                _framed(struct.pack(f"<{size}d", *fractions)),
                _framed(struct.pack(f"<{size}d", *(v / step for v in fractions))),
                self.stats[tail:],
            )
        )
