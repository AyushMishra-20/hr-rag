"""Shared embedding and database code."""
import os
import chromadb

USE_GEMINI = bool(os.getenv("GEMINI_API_KEY"))
MODEL = "gemini-embedding-2"

def embed(texts, titles=None):
    """Pass titles for document chunks; leave it out for questions."""
    if titles:
        texts = [f"title: {t} | text: {x}" for t, x in zip(titles, texts)]
    elif USE_GEMINI:
        texts = [f"task: question answering | query: {x}" for x in texts]

    if USE_GEMINI:
        from google import genai
        client = genai.Client()
        # One call per text, so that each text gets its own vector.
        return [client.models.embed_content(model=MODEL, contents=t).embeddings[0].values
                for t in texts]

    # Offline fallback: matches words, not meaning. Only for testing the pipeline.
    from sklearn.feature_extraction.text import HashingVectorizer
    vectorizer = HashingVectorizer(n_features=4096, stop_words="english", alternate_sign=False)
    return vectorizer.transform(texts).toarray().tolist()

def get_collection(reset=False):
    db = chromadb.PersistentClient(path="chroma_db")
    name = "hr_gemini" if USE_GEMINI else "hr_offline"
    if reset and name in [c.name for c in db.list_collections()]:
        db.delete_collection(name)
    return db.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})
