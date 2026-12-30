import chromadb

db = chromadb.PersistentClient(path="chroma_db")

for item in db.list_collections():
    collection = db.get_collection(item.name)
    data = collection.get(include=["documents", "metadatas", "embeddings"])
    print(f"\n=== {item.name}: {len(data['ids'])} sections ===")

    for section_id, text, meta, vector in zip(
        data["ids"], data["documents"], data["metadatas"], data["embeddings"]
    ):
        print(f"\n{section_id} | {meta['title']}, section {meta['section']}, page {meta['page']}")
        print(text)
        print(f"Vector: {len(vector)} numbers, starting {[round(float(x), 4) for x in vector[:5]]}")