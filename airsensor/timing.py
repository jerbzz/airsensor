"""Monotonic deadlines for sampling, reporting and LCD refresh."""


def next_deadline(previous: float, interval: float, now: float) -> float:
    """Keep a steady cadence without replaying missed cycles after a delay."""
    due = previous + interval
    return due if due > now else now + interval
