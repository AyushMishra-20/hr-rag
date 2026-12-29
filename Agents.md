# HR Policy Assistant
- Stack: Python, FastAPI, ChromaDB, Gemini API, Streamlit.
- Answer only from retrieved policy text. Never invent policy.
- Every answer cites document name, section and page.
- If the context is insufficient, say so and direct the user to HR.
- Keep API keys in .env and never commit them.
- Use fictional data only.
- Write tests for each module and run them before finishing.
- Keep code simple and commented; I need to be able to explain it.
- Check current official docs for model names and library APIs.