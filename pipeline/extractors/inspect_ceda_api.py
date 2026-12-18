
import os
import json
import requests
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("CEDA_API_TOKEN")

if not TOKEN:
    raise RuntimeError("CEDA_API_TOKEN missing from .env")

URL = "https://api.ceda.ashoka.edu.in/v1/agmarknet/geographies"

HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/json",
}

def main():
    print("Fetching CEDA geography master...")

    response = requests.get(
        URL,
        headers=HEADERS,
        timeout=30
    )

    print("HTTP STATUS:", response.status_code)
    response.raise_for_status()

    payload = response.json()

    print("\nRESPONSE PREVIEW:")
    print(json.dumps(payload, indent=2, ensure_ascii=False)[:10000])

    output_dir = "data/reference"
    os.makedirs(output_dir, exist_ok=True)

    output_path = os.path.join(
        output_dir,
        "ceda_geography_master.json"
    )

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(payload, file, indent=2, ensure_ascii=False)

    print("\nSaved geography master:", output_path)

if __name__ == "__main__":
    main()
