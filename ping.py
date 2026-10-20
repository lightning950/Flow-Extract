import os, time
from dotenv import load_dotenv
from google import genai

load_dotenv()
client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])

start = time.time()
try:
    r = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents="Reply with the word ok.",
    )
    print("Response:", r.text, f"({time.time() - start:.1f}s)")
except Exception as e:
    print(f"{e.__class__.__name__}: {str(e)[:500]}")

print("\nModels available to your key:")
try:
    for m in client.models.list():
        print(" ", m.name)
except Exception as e:
    print(f"Could not list models: {e.__class__.__name__}")