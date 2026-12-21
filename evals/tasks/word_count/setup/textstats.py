def count_words(text: str) -> int:
    """Return the number of words in text."""
    return len(text.strip())


if __name__ == "__main__":
    sample = "We study cross-tenant leakage in RAG apps."
    print(count_words(sample))
