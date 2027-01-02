"""Worksheet-driven box summaries from the observations and a named quantile rule."""

import bisect
import math
import statistics
from collections import Counter


def percentile(ordered, percent, method=None):
    if method == "hazen":
        # Linear between the plotting positions (i - 0.5) / n, flat beyond the end samples.
        at = min(max(len(ordered) * percent / 100 - 0.5, 0), len(ordered) - 1)
        index = min(math.floor(at), len(ordered) - 2)
        part = at - index
        return ordered[index] * (1 - part) + ordered[index + 1] * part
    # At an exact empirical step take the midpoint of the adjacent observations.
    # Integer arithmetic also handles the native 2.5 and 97.5 percentiles.
    numerator, denominator = float(percent).as_integer_ratio()
    index, remainder = divmod(len(ordered) * numerator, 100 * denominator)
    if remainder or index == 0:
        return ordered[index]
    if index == len(ordered):
        return ordered[-1]
    return ordered[index - 1] / 2 + ordered[index] / 2


def bin_index(value, low, step):
    """Use the right-hand interval at a floating-point decimal boundary."""
    index = (value - low) / step
    if not math.isfinite(index):
        raise ValueError("Non-finite histogram coordinate")
    nearest = round(index)
    tolerance = 4 * (math.ulp(value) + math.ulp(low) + math.ulp(nearest * step))
    return nearest if abs((value - low) - nearest * step) <= tolerance else math.floor(index)


def histogram_extent(values, spec, limit):
    first, step = spec["start"], spec["step"]
    left = bin_index(min(values), first, step)
    right = bin_index(max(values), first, step) + 1
    if "bins" in spec:
        left, right = min(0, left), max(spec["bins"], right)
    if right - left > limit or not all(
        math.isfinite(first + (i + 0.5) * step) for i in (left, right - 1)
    ):
        raise ValueError("Histogram exceeds the chart bin budget")
    return left, right


def count_coordinates(start, step, counts, left=0):
    """Empty bins have neither an outline nor a pickable rectangle."""
    return (
        [start + (left + i + 0.5) * step for i, count in enumerate(counts) if count],
        [count for count in counts if count],
    )


def histogram(values, spec, *, limit, groups=None):
    """Bin the measurements on the common grid and apply their requested normalization."""
    first, step = spec["start"], spec["step"]
    left, right = histogram_extent(values, spec, limit)
    counts = [0] * (right - left)
    group_key = list(dict.fromkeys(groups))[spec["group_index"]] if groups is not None else None
    observations = (
        values
        if groups is None
        else (value for value, group in zip(values, groups, strict=True) if group == group_key)
    )
    for value in observations:
        counts[bin_index(value, first, step) - left] += 1
    if spec.get("normalization") == "count":
        return count_coordinates(first, step, counts, left)
    peak = max(counts)
    return (
        [first + (i + 0.5) * step for i in range(left, right)],
        [count / peak * spec["height"] for count in counts],
    )


def histogram_normal(values, spec):
    """Normal curve through the peak of the probability-density histogram."""
    counts = Counter(bin_index(v, spec["start"], spec["step"]) for v in values)
    peak = max(counts.values()) / len(values) / spec["step"]
    mean, sd = statistics.mean(values), statistics.stdev(values)
    if not sd or not math.isfinite(peak):
        raise ValueError("A histogram normal curve requires nonzero spread and a finite height")
    # Origin stops the trace at half a percent of its peak at either end.
    end = math.sqrt(2 * math.log(200))
    z = [end * (i / 1000 - 1) for i in range(2001)]
    return [mean + sd * t for t in z], [peak * math.exp(-0.5 * t * t) for t in z]


def five_numbers(ordered, coefficient=None, method=None):
    """Return quartiles and either min/max or the most distant samples inside the IQR fences."""
    q1, median, q3 = (percentile(ordered, p, method) for p in (25, 50, 75))
    if coefficient is None:
        return q1, median, q3, ordered[0], ordered[-1]
    span = (q3 - q1) * coefficient
    lower = ordered[bisect.bisect_left(ordered, q1 - span)]
    upper = ordered[bisect.bisect_right(ordered, q3 + span) - 1]
    return q1, median, q3, lower, upper


def notch_limits(q1, median, q3, count, coefficient=1.58):
    half = coefficient * ((q3 - q1) / math.sqrt(count))
    return median - half, median + half


def notched_coordinates(spec, x, sample):
    return box_coordinates(spec, x, sample, notched=True)


def box_coordinates(spec, x, sample, *, notched, cached_bins=None):
    """One drawable component of a quartile box with 1.5-IQR whiskers."""
    part = spec["part"]
    if part == "mean":
        return [x], [statistics.mean(sample)]
    if part == "sd_interval":
        mean, sd = statistics.mean(sample), statistics.stdev(sample)
        return [x, x], [mean - sd, mean + sd]
    if part == "binned_points":
        bins = spec["binning"]
        indices = [bin_index(v, bins["start"], bins["step"]) for v in sample]
        occupied = set(cached_bins["occupied"]) if cached_bins else None
        peak = cached_bins["peak"] if cached_bins else max(Counter(indices).values())
        ranks = Counter()
        seats, values = [], []
        for index, value in zip(indices, sample, strict=True):
            if occupied is not None and index not in occupied:
                continue
            seats.append(x + bins["height"] * (ranks[index] / peak))
            values.append(
                value
                if bins.get("placement") == "sample"
                else bins["start"] + (index + 0.5) * bins["step"]
            )
            ranks[index] += 1
        return seats, values
    ordered, method = sorted(sample), spec.get("quantile_method")
    if part == "percentile_interval":
        return [x, x], [percentile(ordered, p, method) for p in (5, 95)]
    q1, median, q3, low, high = five_numbers(
        ordered, None if spec.get("whiskers") == "min_max" else 1.5, method
    )
    if part in ("inner_outliers", "extreme_outliers"):
        span = 3 * (q3 - q1)
        extreme = part == "extreme_outliers"
        ys = [
            v
            for v in sample
            if (v < low or v > high) and (v < q1 - span or v > q3 + span) == extreme
        ]
        return [x] * len(ys), ys
    if part == "outliers":
        ys = [v for v in sample if v < low or v > high]
        return [x] * len(ys), ys
    if part in ("lower", "upper"):
        start, end = (q1, low) if part == "lower" else (q3, high)
        return ([], []) if start == end else ([x, x], [start, end])
    half = spec["width"] / 2
    if part != "body":
        y = {"median": median, "low_cap": low, "high_cap": high}[part]
        return [x - half, x + half], [y, y]
    left, right = x - half, x + half
    if not notched:
        return [left, right, right, left], [q1, q1, q3, q3]
    neck = half * spec["neck_fraction"]
    bottom, top = notch_limits(q1, median, q3, len(sample), spec.get("notch_iqr", 1.58))
    return (
        [left, right, right, x + neck, right, right, left, left, x - neck, left],
        [q1, q1, bottom, median, top, q3, q3, top, median, bottom],
    )


def derived(spec, observations):
    if not observations or any(
        type(v) not in (float, int) or not math.isfinite(v) for v in observations
    ):
        raise ValueError("Box summaries require finite observations")
    ordered = sorted(observations)
    if spec.get("calculation", {}).get("whiskers") == "min_max":
        q1, median, q3, lower, upper = five_numbers(ordered)
        return {
            spec["quartiles"]: [q1, median, q3],
            spec["whiskers"]: [lower, upper],
            spec["extrema"]: [ordered[0], ordered[-1]],
            spec["percentiles"]: [percentile(ordered, 1), percentile(ordered, 99)],
            spec["mean"]: [statistics.mean(ordered)],
        }
    q1, median, q3, lower, upper = five_numbers(
        ordered, spec["whisker_iqr"], spec.get("quantile_method")
    )
    columns = {
        spec["q1"]: [q1, q1],
        spec["q3"]: [q3, q3],
        spec["lower"]: [q1, lower, lower, lower],
        spec["upper"]: [q3, upper, upper, upper],
    }
    if "median" in spec:
        columns[spec["median"]] = [median, median]
    return columns
