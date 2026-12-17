"""Synthetic data generator: registers N fake patients and books appointments through the public API
(no real people; names are random combinations). Seed data for each service lives in its startup code.
python data/generate_synthetic.py --base http://<gateway> --patients 20"""
import argparse, datetime as dt, random
import httpx

FIRST = ["Aarav", "Diya", "Kabir", "Meera", "Rohan", "Saanvi", "Vikram", "Anika", "Ishaan", "Tara", "Neel", "Riya"]
LAST = ["Sharma", "Iyer", "Reddy", "Nair", "Gupta", "Das", "Khan", "Patel", "Menon", "Joshi"]
ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://localhost:8088"); ap.add_argument("--patients", type=int, default=10); a = ap.parse_args()
c = httpx.Client(base_url=a.base + "/api", timeout=30)
c.headers["authorization"] = "Bearer " + c.post("/identity/v1/auth/login", json={"username": "reception1", "password": "Passw0rd!"}).json()["access_token"]
random.seed(42); made = booked = 0
for i in range(a.patients):
    body = {"first_name": random.choice(FIRST), "last_name": random.choice(LAST), "dob": f"{random.randint(1950, 2015)}-{random.randint(1, 12):02d}-{random.randint(1, 28):02d}",
            "gender": random.choice(["female", "male"]), "phone": f"+9190000{random.randint(10000, 99999)}", "consent_given": True}
    r = c.post("/patient/v1/patients", json=body)
    if r.status_code != 201 and r.status_code != 200:
        continue
    made += 1; pid = r.json()["id"]
    day = (dt.date.today() + dt.timedelta(days=random.randint(1, 7))).isoformat()
    slots = c.get("/appointment/v1/appointments/search-slots", params={"department": random.choice(["general_medicine", "cardiology", "dermatology", "orthopaedics"]), "date": day}).json()
    if slots and c.post("/appointment/v1/appointments", json={"patient_id": pid, "slot_id": random.choice(slots)["id"], "channel": "reception"}).status_code < 300:
        booked += 1
print(f"registered {made} synthetic patients, booked {booked} appointments")
