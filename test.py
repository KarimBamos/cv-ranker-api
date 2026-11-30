import os
import time
from dotenv import load_dotenv
from google import genai
from google.genai.errors import ServerError

load_dotenv()

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
models_to_try = [
    os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").removeprefix("models/"),
    os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite").removeprefix("models/"),
]

for model_name in models_to_try:
    for attempt in range(1, 3):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents="Réponds simplement : OK",
            )
            print(f"[{model_name}] {resp.text}")
            raise SystemExit(0)
        except ServerError as exc:
            print(f"Erreur serveur ({exc.code}) sur {model_name} (essai {attempt}/2)...")
            time.sleep(2)
        except Exception as exc:
            print(f"Erreur sur {model_name} : {exc}")
            break