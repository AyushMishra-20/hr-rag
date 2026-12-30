"""Shared embedding and database code."""
import os
import chromadb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
CHROMA_DIR = os.path.join(BASE_DIR, "chroma_db")


def load_env(dotenv_path=ENV_PATH):
    """Load variables from .env without overriding existing environment variables."""
    from dotenv import load_dotenv
    return load_dotenv(dotenv_path=dotenv_path, override=False)


# Load .env before reading GEMINI_API_KEY; shell env vars still take precedence.
load_env()
USE_GEMINI = bool(os.getenv("GEMINI_API_KEY"))
MODEL = "gemini-embedding-2"

def embed(texts, titles=None):
    """Pass titles for document chunks; leave it out for questions."""
    use_gemini = bool(os.getenv("GEMINI_API_KEY"))
    if titles:
        texts = [f"title: {t} | text: {x}" for t, x in zip(titles, texts)]
    elif use_gemini:
        texts = [f"task: question answering | query: {x}" for x in texts]

    if use_gemini:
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
    use_gemini = bool(os.getenv("GEMINI_API_KEY"))
    db = chromadb.PersistentClient(path=CHROMA_DIR)
    name = "hr_gemini" if use_gemini else "hr_offline"
    if reset and name in [c.name for c in db.list_collections()]:
        db.delete_collection(name)
    return db.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})
