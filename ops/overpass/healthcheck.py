"""Check the real local query engine, not merely the nginx process."""
import json
import sys
import urllib.parse
import urllib.request

query = '[out:json][timeout:3];node(1);out;'
url = 'http://127.0.0.1/api/interpreter?' + urllib.parse.urlencode({'data': query})
try:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=6) as response:
        data = json.load(response)
    if data.get('remark') or not isinstance(data.get('elements'), list):
        raise ValueError('Query engine returned an incomplete response')
    if not data.get('osm3s', {}).get('timestamp_osm_base'):
        raise ValueError('Data timestamp missing')
    print(data['osm3s']['timestamp_osm_base'])
except Exception as error:
    print(type(error).__name__, file=sys.stderr)
    sys.exit(1)
