# HR Policy RAG: data and retrieval

    pip install -r requirements.txt
    python make_policies.py
    python eval/make_questions.py
    python ingest.py
    python search.py --eval
    python search.py "Can I take earned leave during probation?"

For Gemini embeddings, set the GEMINI_API_KEY environment variable
(Windows PowerShell: $env:GEMINI_API_KEY="your-key"; macOS/Linux: export GEMINI_API_KEY=your-key),
then run ingest.py again. A .env file is not loaded automatically.
Without a key, a word-matching fallback is used.

All company names and policies are fictional.
