# Dependency and Configuration Audit
Python 3.12.3. requirements.txt (26 lines, unpinned): fastapi uvicorn httpx motor(x2) chromadb pypdf python-docx python-pptx
beautifulsoup4 pandas openpyxl apscheduler tavily-python groq google-genai certifi aiofiles pymupdf pillow
rapidocr-onnxruntime python-multipart sentence-transformers torch edge-tts pymongo>=4.6,<5 motor>=3.3,<4.
Heavy/optional: torch, sentence-transformers, rapidocr-onnxruntime, edge-tts, chromadb -> move to requirements-optional.txt.
Missing for plan: sympy, numpy (math engine), pytest/pytest-asyncio (dev). Installed lean set imports and passes 475 tests.
Env var NAMES seen: MONGODB_URI, TELEGRAM_WEBHOOK_SECRET, ARIA_OWNER_TELEGRAM_ID, ARIA_OWNER_APP_SECRET,
ARIA_APP_TOKEN_SECRET, ARIA_STRICT_NO_LLM (default 1 in integrations/nvidia_nim.py). Full list: NOT YET extracted (.env.example not diffed).
External services: Telegram, MongoDB (optional), Render hosting (warning in logs), Google, GitHub, NVIDIA NIM, Groq, Tavily.
Warning: proactive DB sits on instance filesystem (lost on Render restart).
