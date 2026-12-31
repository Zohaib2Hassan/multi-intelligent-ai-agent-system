# ADR-001: Search by words and meaning, and check every citation in code

Status: accepted, 1 January 2027

## Decision

1. Passages are found with SQLite's full-text search (BM25). Search by meaning (Gemini embeddings, 256 numbers per passage) is optional and off by default.
2. The two result lists are joined with reciprocal rank fusion, `1 / (60 + rank)`. There is no separate reranking model.
3. If the chosen files are short (24,000 characters for a question, 60,000 for a whole-file task), the AI gets all passages and no search is needed.
4. Before an answer is shown, code checks that each cited passage belongs to a chosen file, that the quote is in it, and that all numbers are in the quote. Then a second AI call,
   which sees only the quotes, must say yes to each sentence. No clear yes means the sentence is removed.
5. The AI never calculates. It chooses a calculation, and code runs it.

## Why

- BM25 finds exact names, codes and clauses. Embeddings find the same idea in other words.
- SQLite is already in the app. A vector database would add a service to install, and one person's files (at most 200) do not need it. All vectors are compared one by one.
- Search by meaning is off by default because it sends the full text of every file to Google, not only the passages a question needs.
- Checks in code cannot be talked out of their rules by text in a file. The second AI call catches what code cannot see: a real quote that does not prove the sentence.

## Price

- Each answer needs two AI requests. Text cannot be streamed, because nothing may be shown before the checks end.
- A correct sentence with a badly copied quote is lost. We prefer a missing sentence to a wrong one.
- Words-only search can miss a passage in a long file when the question uses other words.
- Comparing vectors one by one gets slow for very large collections.
