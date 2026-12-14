"""Select a sourced whole-station record without merging its access points."""
import re
import unicodedata

STATION_SELECTION_POLICY = "exact-whole-station-v1"


def display_name(value):
    value=unicodedata.normalize("NFKC",value).strip()
    # A postal code is presentation metadata; line/exit annotations are not.
    value=re.sub(r"\s*\(\d{6}\)\s*$","",value)
    value=re.sub(r"^(?:新加坡|singapore)[\s,，]+","",value,flags=re.I)
    return " ".join(value.casefold().split())


def whole_station_record(query, places):
    """Only a unique official record matching the complete station name wins.

    A line, exit, address, station alias or non-station business query does not
    qualify. Multiple exact matches remain ambiguous. Coordinates stay intact.
    """
    name=display_name(query)
    if not re.fullmatch(r".+\s+(?:mrt|metro|railway|train)\s+station",name):
        return None
    matches={p.id:p for p in places if p.source=="OneMap search" and
             p.location_kind not in ("area","checkpoint") and display_name(p.name)==name}
    return next(iter(matches.values())) if len(matches)==1 else None


def station_family(query, places):
    """Name annotations may be related records, but do not imply co-location."""
    name=display_name(query)
    return bool(places) and all(
        display_name(re.sub(r"\([^()]*\)","",unicodedata.normalize("NFKC",p.name)))==name
        and p.source=="OneMap search" for p in places)


def station_detail_requested(query):
    return bool(re.search(r"\b(?:mrt|metro|railway|train)\s+station\s*\(",display_name(query)))
