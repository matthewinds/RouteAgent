"""Keep acquisition time independent of the semantic planning clock."""
from datetime import datetime, timedelta, timezone

ACQUISITION_EXTENSION = "routeagent_acquisition"
TEMPORAL_POLICY = "asof-acquisition-v1"


def wall_now():
    return datetime.now(timezone.utc)


def response_acquisition(response, fallback):
    """Replay without a timestamp is explicitly unknown, never dated to today.

    The fallback is only a compatibility placeholder for the required datetime
    field; ``known=False`` prevents it from supporting dynamic verification.
    """
    metadata = response.extensions.get(ACQUISITION_EXTENSION)
    if metadata is None:
        return wall_now(), True
    value = metadata.get("recorded_at")
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is not None:
            return stamp, True
    except (ValueError, TypeError):
        pass
    return fallback(), False


# Live planning: sixty seconds covers request completion and clock skew; it does
# not authorise observations collected minutes after the as-of time. Research
# runs freeze "now" at the run start. The harness records a separate cutoff
# policy: legacy runs used the traffic freshness window, while new recordings
# can pin a stricter cutoff without changing the traffic observation lifetime.
AS_OF_TOLERANCE_S = 60


def evidence_fresh(evidence, reference, *, tolerance_s=None):
    """An unexpired value from after the as-of cutoff is not current evidence."""
    cutoff = reference + timedelta(seconds=AS_OF_TOLERANCE_S if tolerance_s is None else tolerance_s)
    return bool(evidence and evidence.acquisition_time_known and
                evidence.retrieved_at <= cutoff and
                (evidence.observed_at is None or evidence.observed_at <= cutoff) and
                evidence.valid_until is not None and evidence.valid_until >= reference)
