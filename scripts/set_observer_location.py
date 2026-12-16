#!/usr/bin/env python3
"""Interactive observer location setup for SatTrack.

Geocodes an address, city/ZIP/area code, or raw GPS coordinates and writes
them into config.json. No manual coordinate lookup required for options 1–2.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "config.json"
EXAMPLE_PATH = REPO_ROOT / "config.example.json"
USER_AGENT = "SatTrack/1.0.12 location-setup"

# Approximate city centers for common US area codes (fallback when user enters
# only a 3-digit area code without a city name).
AREA_CODE_CITIES: dict[str, str] = {
    "201": "Jersey City, NJ",
    "202": "Washington, DC",
    "203": "New Haven, CT",
    "205": "Birmingham, AL",
    "206": "Seattle, WA",
    "207": "Portland, ME",
    "208": "Boise, ID",
    "209": "Stockton, CA",
    "210": "San Antonio, TX",
    "212": "New York, NY",
    "213": "Los Angeles, CA",
    "214": "Dallas, TX",
    "215": "Philadelphia, PA",
    "216": "Cleveland, OH",
    "217": "Springfield, IL",
    "218": "Duluth, MN",
    "219": "Gary, IN",
    "224": "Arlington Heights, IL",
    "225": "Baton Rouge, LA",
    "228": "Gulfport, MS",
    "229": "Albany, GA",
    "231": "Muskegon, MI",
    "234": "Akron, OH",
    "239": "Fort Myers, FL",
    "240": "Rockville, MD",
    "248": "Troy, MI",
    "251": "Mobile, AL",
    "252": "Greenville, NC",
    "253": "Tacoma, WA",
    "254": "Waco, TX",
    "256": "Huntsville, AL",
    "260": "Fort Wayne, IN",
    "262": "Kenosha, WI",
    "267": "Philadelphia, PA",
    "269": "Kalamazoo, MI",
    "270": "Bowling Green, KY",
    "281": "Houston, TX",
    "301": "Bethesda, MD",
    "302": "Wilmington, DE",
    "303": "Denver, CO",
    "304": "Charleston, WV",
    "305": "Miami, FL",
    "307": "Cheyenne, WY",
    "308": "Grand Island, NE",
    "309": "Peoria, IL",
    "310": "Los Angeles, CA",
    "312": "Chicago, IL",
    "313": "Detroit, MI",
    "314": "St. Louis, MO",
    "315": "Syracuse, NY",
    "316": "Wichita, KS",
    "317": "Indianapolis, IN",
    "318": "Shreveport, LA",
    "319": "Cedar Rapids, IA",
    "320": "St. Cloud, MN",
    "321": "Orlando, FL",
    "323": "Los Angeles, CA",
    "325": "Abilene, TX",
    "330": "Akron, OH",
    "331": "Aurora, IL",
    "334": "Montgomery, AL",
    "336": "Greensboro, NC",
    "337": "Lafayette, LA",
    "339": "Boston, MA",
    "346": "Houston, TX",
    "347": "New York, NY",
    "351": "Lowell, MA",
    "352": "Gainesville, FL",
    "360": "Olympia, WA",
    "361": "Corpus Christi, TX",
    "364": "Bowling Green, KY",
    "380": "Columbus, OH",
    "385": "Salt Lake City, UT",
    "386": "Daytona Beach, FL",
    "401": "Providence, RI",
    "402": "Omaha, NE",
    "404": "Atlanta, GA",
    "405": "Oklahoma City, OK",
    "406": "Billings, MT",
    "407": "Orlando, FL",
    "408": "San Jose, CA",
    "409": "Beaumont, TX",
    "410": "Baltimore, MD",
    "412": "Pittsburgh, PA",
    "413": "Springfield, MA",
    "414": "Milwaukee, WI",
    "415": "San Francisco, CA",
    "417": "Springfield, MO",
    "419": "Toledo, OH",
    "423": "Chattanooga, TN",
    "424": "Los Angeles, CA",
    "425": "Bellevue, WA",
    "430": "Tyler, TX",
    "432": "Midland, TX",
    "434": "Lynchburg, VA",
    "435": "Logan, UT",
    "440": "Parma, OH",
    "442": "Oceanside, CA",
    "443": "Baltimore, MD",
    "458": "Eugene, OR",
    "463": "Indianapolis, IN",
    "469": "Dallas, TX",
    "470": "Atlanta, GA",
    "475": "Bridgeport, CT",
    "478": "Macon, GA",
    "479": "Fort Smith, AR",
    "480": "Scottsdale, AZ",
    "484": "Allentown, PA",
    "501": "Little Rock, AR",
    "502": "Louisville, KY",
    "503": "Portland, OR",
    "504": "New Orleans, LA",
    "505": "Albuquerque, NM",
    "507": "Rochester, MN",
    "508": "Worcester, MA",
    "509": "Spokane, WA",
    "510": "Oakland, CA",
    "512": "Austin, TX",
    "513": "Cincinnati, OH",
    "515": "Des Moines, IA",
    "516": "Hempstead, NY",
    "517": "Lansing, MI",
    "518": "Albany, NY",
    "520": "Tucson, AZ",
    "530": "Redding, CA",
    "531": "Omaha, NE",
    "534": "Eau Claire, WI",
    "539": "Tulsa, OK",
    "540": "Roanoke, VA",
    "541": "Eugene, OR",
    "551": "Jersey City, NJ",
    "559": "Fresno, CA",
    "561": "West Palm Beach, FL",
    "562": "Long Beach, CA",
    "563": "Davenport, IA",
    "564": "Everett, WA",
    "567": "Toledo, OH",
    "570": "Scranton, PA",
    "571": "Arlington, VA",
    "573": "Columbia, MO",
    "574": "South Bend, IN",
    "575": "Las Cruces, NM",
    "580": "Lawton, OK",
    "585": "Rochester, NY",
    "586": "Warren, MI",
    "601": "Jackson, MS",
    "602": "Phoenix, AZ",
    "603": "Manchester, NH",
    "605": "Sioux Falls, SD",
    "606": "Ashland, KY",
    "607": "Binghamton, NY",
    "608": "Madison, WI",
    "609": "Trenton, NJ",
    "610": "Allentown, PA",
    "612": "Minneapolis, MN",
    "614": "Columbus, OH",
    "615": "Nashville, TN",
    "616": "Grand Rapids, MI",
    "617": "Boston, MA",
    "618": "Belleville, IL",
    "619": "San Diego, CA",
    "620": "Hutchinson, KS",
    "623": "Glendale, AZ",
    "626": "Pasadena, CA",
    "628": "San Francisco, CA",
    "629": "Nashville, TN",
    "630": "Aurora, IL",
    "631": "Brentwood, NY",
    "636": "St. Charles, MO",
    "641": "Mason City, IA",
    "646": "New York, NY",
    "650": "San Mateo, CA",
    "651": "St. Paul, MN",
    "657": "Anaheim, CA",
    "660": "Sedalia, MO",
    "661": "Bakersfield, CA",
    "662": "Tupelo, MS",
    "667": "Baltimore, MD",
    "669": "San Jose, CA",
    "678": "Atlanta, GA",
    "681": "Charleston, WV",
    "682": "Fort Worth, TX",
    "701": "Fargo, ND",
    "702": "Las Vegas, NV",
    "703": "Arlington, VA",
    "704": "Charlotte, NC",
    "706": "Augusta, GA",
    "707": "Santa Rosa, CA",
    "708": "Cicero, IL",
    "712": "Sioux City, IA",
    "713": "Houston, TX",
    "714": "Anaheim, CA",
    "715": "Wausau, WI",
    "716": "Buffalo, NY",
    "717": "Lancaster, PA",
    "718": "Brooklyn, NY",
    "719": "Colorado Springs, CO",
    "720": "Denver, CO",
    "724": "New Castle, PA",
    "725": "Las Vegas, NV",
    "727": "St. Petersburg, FL",
    "731": "Jackson, TN",
    "732": "New Brunswick, NJ",
    "734": "Ann Arbor, MI",
    "737": "Austin, TX",
    "740": "Newark, OH",
    "743": "Greensboro, NC",
    "747": "Los Angeles, CA",
    "754": "Fort Lauderdale, FL",
    "757": "Virginia Beach, VA",
    "760": "Oceanside, CA",
    "762": "Augusta, GA",
    "763": "Brooklyn Park, MN",
    "765": "Lafayette, IN",
    "769": "Jackson, MS",
    "770": "Marietta, GA",
    "772": "Port St. Lucie, FL",
    "773": "Chicago, IL",
    "774": "Worcester, MA",
    "775": "Reno, NV",
    "779": "Rockford, IL",
    "781": "Boston, MA",
    "785": "Topeka, KS",
    "786": "Miami, FL",
    "801": "Salt Lake City, UT",
    "802": "Burlington, VT",
    "803": "Columbia, SC",
    "804": "Richmond, VA",
    "805": "Santa Barbara, CA",
    "806": "Lubbock, TX",
    "808": "Honolulu, HI",
    "810": "Flint, MI",
    "812": "Evansville, IN",
    "813": "Tampa, FL",
    "814": "Erie, PA",
    "815": "Rockford, IL",
    "816": "Kansas City, MO",
    "817": "Fort Worth, TX",
    "818": "Los Angeles, CA",
    "828": "Asheville, NC",
    "830": "New Braunfels, TX",
    "831": "Salinas, CA",
    "832": "Houston, TX",
    "843": "Charleston, SC",
    "845": "Poughkeepsie, NY",
    "847": "Elgin, IL",
    "848": "New Brunswick, NJ",
    "850": "Tallahassee, FL",
    "856": "Camden, NJ",
    "857": "Boston, MA",
    "858": "San Diego, CA",
    "859": "Lexington, KY",
    "860": "Hartford, CT",
    "862": "Newark, NJ",
    "863": "Lakeland, FL",
    "864": "Greenville, SC",
    "865": "Knoxville, TN",
    "870": "Jonesboro, AR",
    "872": "Chicago, IL",
    "878": "Pittsburgh, PA",
    "901": "Memphis, TN",
    "903": "Tyler, TX",
    "904": "Jacksonville, FL",
    "906": "Marquette, MI",
    "907": "Anchorage, AK",
    "908": "Elizabeth, NJ",
    "909": "San Bernardino, CA",
    "910": "Fayetteville, NC",
    "912": "Savannah, GA",
    "913": "Kansas City, KS",
    "914": "Yonkers, NY",
    "915": "El Paso, TX",
    "916": "Sacramento, CA",
    "917": "New York, NY",
    "918": "Tulsa, OK",
    "919": "Raleigh, NC",
    "920": "Green Bay, WI",
    "925": "Concord, CA",
    "928": "Flagstaff, AZ",
    "929": "New York, NY",
    "930": "Evansville, IN",
    "931": "Clarksville, TN",
    "936": "Conroe, TX",
    "937": "Dayton, OH",
    "938": "Huntsville, AL",
    "940": "Denton, TX",
    "941": "Sarasota, FL",
    "947": "Troy, MI",
    "949": "Irvine, CA",
    "951": "Riverside, CA",
    "952": "Bloomington, MN",
    "954": "Fort Lauderdale, FL",
    "956": "Laredo, TX",
    "959": "Hartford, CT",
    "970": "Fort Collins, CO",
    "971": "Portland, OR",
    "972": "Plano, TX",
    "973": "Newark, NJ",
    "975": "Kansas City, MO",
    "978": "Lowell, MA",
    "979": "College Station, TX",
    "980": "Charlotte, NC",
    "984": "Raleigh, NC",
    "985": "Hammond, LA",
    "989": "Saginaw, MI",
}


def _load_config() -> dict:
    if not CONFIG_PATH.exists():
        if EXAMPLE_PATH.exists():
            CONFIG_PATH.write_text(EXAMPLE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            print(f"[!] Missing {CONFIG_PATH} and {EXAMPLE_PATH}", file=sys.stderr)
            sys.exit(1)
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _nominatim_search(query: str) -> dict | None:
    params = urllib.parse.urlencode({"q": query, "format": "json", "limit": 1})
    url = f"https://nominatim.openstreetmap.org/search?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[!] Geocoding failed: {exc}", file=sys.stderr)
        return None
    time.sleep(1.1)  # Nominatim usage policy: max 1 req/sec
    if not data:
        return None
    hit = data[0]
    return {
        "name": hit.get("display_name", query),
        "latitude": float(hit["lat"]),
        "longitude": float(hit["lon"]),
    }


def _geocode_zip(zip_code: str) -> dict | None:
    url = f"https://api.zippopotam.us/us/{urllib.parse.quote(zip_code)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    places = data.get("places") or []
    if not places:
        return None
    place = places[0]
    city = place.get("place name", "")
    state = place.get("state abbreviation", "")
    lat = float(place["latitude"])
    lon = float(place["longitude"])
    label = f"{city}, {state} {zip_code}".strip()
    return {"name": label, "latitude": lat, "longitude": lon}


def _parse_gps(raw: str) -> dict | None:
    raw = raw.strip().replace(" ", "")
    parts = re.split(r"[,;]", raw)
    if len(parts) != 2:
        return None
    try:
        lat = float(parts[0])
        lon = float(parts[1])
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"name": f"{lat:.5f}, {lon:.5f}", "latitude": lat, "longitude": lon}


def _resolve_query(raw: str) -> dict | None:
    raw = raw.strip()
    if not raw:
        return None

    gps = _parse_gps(raw)
    if gps:
        return gps

    if re.fullmatch(r"\d{5}", raw):
        hit = _geocode_zip(raw)
        if hit:
            return hit

    if re.fullmatch(r"\d{3}", raw):
        city = AREA_CODE_CITIES.get(raw)
        if city:
            print(f"    Using representative city for area code {raw}: {city}")
            return _nominatim_search(city)
        print(f"    Unknown area code {raw} — enter a city name to go with it.")
        city = input(f"    City for area code {raw}: ").strip()
        if city:
            return _nominatim_search(f"{city}, USA")

    return _nominatim_search(raw)


def _prompt_elevation(default: float = 180.0) -> float:
    raw = input(f"  Elevation in meters [{default}]: ").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        print(f"    Using default elevation {default} m")
        return default


def _prompt_label(default: str) -> str:
    raw = input(f"  Display name for this site [{default}]: ").strip()
    return raw or default


def main() -> int:
    print()
    print("  SatTrack — observation location setup")
    print("  -----------------------------------")
    print("  Where is your ground station? Pick one:")
    print("    1) Street address       (e.g. 123 Main St, Dallas TX)")
    print("    2) City, ZIP, or area code  (e.g. Plano TX, 75074, or 214)")
    print("    3) GPS coordinates      (e.g. 33.0198, -96.6989)")
    print()

    choice = input("  Choice [1/2/3]: ").strip() or "2"
    prompts = {
        "1": "  Enter your street address: ",
        "2": "  Enter city, state, ZIP, or area code: ",
        "3": "  Enter latitude, longitude: ",
    }
    prompt = prompts.get(choice, prompts["2"])
    raw = input(prompt).strip()
    if not raw:
        print("[!] No location entered.", file=sys.stderr)
        return 1

    print("  Looking up location ...")
    hit = _resolve_query(raw)
    if not hit:
        print("[!] Could not find that location. Try a more specific address.", file=sys.stderr)
        return 1

    print(f"  Found: {hit['name']}")
    print(f"         {hit['latitude']:.5f}, {hit['longitude']:.5f}")

    label = _prompt_label(hit["name"].split(",")[0].strip())
    elev = _prompt_elevation()

    cfg = _load_config()
    cfg["observer"] = {
        "name": label,
        "latitude": round(hit["latitude"], 6),
        "longitude": round(hit["longitude"], 6),
        "elevation_m": elev,
    }
    _save_config(cfg)
    print(f"\n[✓] Saved observer location to {CONFIG_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
