import os
import json
import datetime
from typing import List, Optional
from dotenv import load_dotenv

from fastapi import FastAPI, BackgroundTasks
from sqlmodel import SQLModel, Field, create_engine, Session, select
from sentence_transformers import SentenceTransformer, util
from openai import OpenAI
import httpx

# 1. Load variables from .env file
load_dotenv()

# 2. Get secrets from environment
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

# Initialize Clients
client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=GROQ_API_KEY # Uses the key loaded from .env
)

embed_model = SentenceTransformer('all-MiniLM-L6-v2')
engine = create_engine("sqlite:///incidents.db")

# --- DATABASE MODELS ---
class Incident(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    status: str 
    severity: str
    impacted_services: str 
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.utcnow)
    summary_vector: Optional[bytes] = Field(default=None)

class AlertSignal(SQLModel):
    source: str
    message: str
    service: str

SQLModel.metadata.create_all(engine)
app = FastAPI()

# --- UTILITIES ---

async def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    async with httpx.AsyncClient() as c:
        try:
            await c.post(url, json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "Markdown"})
        except Exception as e:
            print(f"Telegram Error: {e}")

def ai_analyze_incident(alerts_context: str):
    prompt = f"""
    Analyze this incident and return ONLY a JSON object:
    Alert: {alerts_context}
    
    JSON format:
    {{
        "severity": "P0/P1/P2",
        "impacted_services": ["service1", "service2"],
        "status_msg": "Public update message"
    }}
    """
    try:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"}
        )
        return json.loads(response.choices[0].message.content)
    except Exception as e:
        print(f"AI Error: {e}")
        return {"severity": "P1", "impacted_services": ["System"], "status_msg": "Investigating issue."}

# --- CORE ENGINE ---

async def process_signal(signal: AlertSignal):
    with Session(engine) as session:
        # 1. Deduplication
        new_vec = embed_model.encode(signal.message)
        active_incidents = session.exec(select(Incident).where(Incident.status != "Resolved")).all()
        
        target_incident = None
        for inc in active_incidents:
            if inc.summary_vector:
                # Reconstruct vector from bytes
                import numpy as np
                old_vec = np.frombuffer(inc.summary_vector, dtype=np.float32)
                similarity = util.cos_sim(new_vec, old_vec)
                if similarity > 0.5:
                    target_incident = inc
                    break

        # 2. AI Analysis
        analysis = ai_analyze_incident(signal.message)
        
        impacted_data = analysis.get('impacted_services', 'General')
        if isinstance(impacted_data, list):
            impacted_str = ", ".join(impacted_data)
        else:
            impacted_str = str(impacted_data)

        if target_incident:
            action_label = "🔄 CORRELATED UPDATE"
            target_incident.impacted_services = impacted_str
        else:
            action_label = "🚨 NEW INCIDENT"
            target_incident = Incident(
                title=signal.message,
                status="Investigating",
                severity=analysis.get('severity', 'P1'),
                impacted_services=impacted_str,
                summary_vector=new_vec.tobytes()
            )
        
        session.add(target_incident)
        session.commit()
        session.refresh(target_incident)

        # 3. Notification
        msg = (
            f"{action_label}\n\n"
            f"**ID:** `{target_incident.id}`\n"
            f"**Severity:** {target_incident.severity}\n"
            f"**Impact:** {target_incident.impacted_services}\n\n"
            f"**Update:** _{analysis.get('status_msg')}_"
        )
        await send_telegram(msg)

@app.post("/webhook")
async def ingest_alert(signal: AlertSignal, bg_tasks: BackgroundTasks):
    bg_tasks.add_task(process_signal, signal)
    return {"status": "processing"}