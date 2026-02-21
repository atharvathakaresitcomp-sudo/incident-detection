import httpx
import time

def fire_alert(msg, service):
    print(f"Firing alert: {msg}")
    httpx.post("http://127.0.0.1:8000/webhook", json={
        "source": "prometheus",
        "message": msg,
        "service": service
    })

# SIMULATION LOGIC
# 1. Fire a Database Alert
fire_alert("PostgreSQL Connection Timeout - Pool Exhausted", "db-cluster-01")

time.sleep(5)

# 2. Fire a related Frontend Alert (The AI should deduplicate this!)
fire_alert("504 Gateway Timeout on /login and /checkout", "frontend-api")