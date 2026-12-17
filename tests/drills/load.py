"""Load/surge drill: concurrent logins + slot searches + bookings against the gateway to exercise HPA, latency alerts and SLO burn.
python tests/drills/load.py --base http://<gateway-ip> --users 30 --seconds 120
"""
import argparse, asyncio, random, time, datetime as dt
import httpx

ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://localhost:8088"); ap.add_argument("--users", type=int, default=20); ap.add_argument("--seconds", type=int, default=60)
a = ap.parse_args(); stats = {"ok": 0, "err": 0, "lat": []}

async def user(c, end):
    r = await c.post("/api/identity/v1/auth/login", json={"username": random.choice(["patient1", "patient2"]), "password": "Passw0rd!"})
    h = {"authorization": "Bearer " + r.json()["access_token"]}
    while time.time() < end:
        d = (dt.date.today() + dt.timedelta(days=random.randint(1, 10))).isoformat()
        t = time.time()
        try:
            r = await c.get(f"/api/appointment/v1/appointments/search-slots?department={random.choice(['general_medicine','cardiology','dermatology','orthopaedics'])}&date={d}", headers=h)
            stats["ok" if r.status_code < 500 else "err"] += 1
        except Exception:
            stats["err"] += 1
        stats["lat"].append(time.time() - t)
        await asyncio.sleep(random.uniform(0.05, 0.3))

async def main():
    async with httpx.AsyncClient(base_url=a.base, timeout=20) as c:
        await asyncio.gather(*[user(c, time.time() + a.seconds) for _ in range(a.users)])
    l = sorted(stats["lat"]); print(f"requests ok={stats['ok']} err={stats['err']} p50={l[len(l)//2]:.3f}s p95={l[int(len(l)*.95)]:.3f}s")
asyncio.run(main())
