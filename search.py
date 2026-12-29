"""Usage: python search.py "your question"   or   python search.py --eval"""
import json, sys
from common import embed, get_collection

def search(question, k=5, allowed_ids=None):
    # Empty allowed list means no section may be read; skip embedding and DB query.
    if allowed_ids is not None and not allowed_ids:
        return []

    query_kwargs = {
        "query_embeddings": embed([question]),
        "n_results": k,
    }
    if allowed_ids is not None:
        query_kwargs["ids"] = list(allowed_ids)
        query_kwargs["n_results"] = min(k, len(allowed_ids))

    r = get_collection().query(**query_kwargs)
    return [{"id": i, "text": t, "distance": d, **m} for i, t, d, m in
            zip(r["ids"][0], r["documents"][0], r["distances"][0], r["metadatas"][0])]

def evaluate():
    questions = [q for q in json.load(open("eval/questions.json")) if q["answerable"]]
    top1 = top3 = 0
    for q in questions:
        ids = [hit["id"] for hit in search(q["question"])]
        top1 += q["source"] == ids[0]
        top3 += q["source"] in ids[:3]
        if q["source"] not in ids[:3]:
            print(f"MISS Q{q['id']}: {q['question']}\n  expected {q['source']}, got {ids[:3]}")
    print(f"Top-1: {top1}/{len(questions)}   Top-3: {top3}/{len(questions)}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "--eval":
        evaluate()
    else:
        for hit in search(" ".join(sys.argv[1:])):
            print(f"\n{hit['title']}, section {hit['section']} (page {hit['page']}), distance {hit['distance']:.3f}\n{hit['text']}")
