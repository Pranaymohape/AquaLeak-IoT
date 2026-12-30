import time
import requests

API_URL = "https://aqualeak-iot.onrender.com//api/sensor-data"

# Fakt 3 fixed readings: Normal, Minor Leak, Major Leak
readings = [
    {"label": "NORMAL",     "inlet_lpm": 5.00, "outlet_lpm": 4.95, "source": "simulator"},
    {"label": "MINOR LEAK", "inlet_lpm": 5.00, "outlet_lpm": 3.80, "source": "simulator"},
    {"label": "MAJOR LEAK", "inlet_lpm": 5.00, "outlet_lpm": 2.00, "source": "simulator"},
]

print("Starting 3-Mode Simulator ->", API_URL)
print("Press Ctrl+C to stop.\n")

step = 0
while True:
    item = readings[step % 3]
    payload = {
        "inlet_lpm": item["inlet_lpm"],
        "outlet_lpm": item["outlet_lpm"],
        "source": item["source"],
    }
    try:
        r = requests.post(API_URL, json=payload, timeout=10)
        print(f"[{item['label']}] Sent {payload} -> {r.status_code}: {r.json()}")
    except Exception as e:
        print("Error:", e)

    step += 1
    time.sleep(3)
