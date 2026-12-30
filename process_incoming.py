"""Interactive CLI using the same grounded RAG pipeline as Teach Buddy Chat."""
from teach_buddy.config import Settings
from teach_buddy.database import Database
from teach_buddy.gemini import Gemini, ProviderError
from teach_buddy.ingest import InputError
from teach_buddy.rag import RAG


def main():
    settings = Settings.from_env()
    if settings.mode != "local":
        raise SystemExit("This CLI is for local SQLite mode only. Use the authenticated web app for cloud documents.")
    db = Database(settings)
    db.initialize()
    rag = RAG(settings, db, Gemini(settings))
    chat = db.new_chat()
    print("Teach Buddy Chat | type /exit to quit")
    while True:
        try:
            question = input("\nAsk a question: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() == "/exit":
            break
        if not question:
            continue
        try:
            result = rag.ask(chat["id"], question, None)
            print(result["answer"])
            for source in result["sources"]:
                location = f"page {source['page']}" if source["kind"] == "pdf" else f"video {source['video_number']}, {source['start']:.2f}–{source['end']:.2f}s"
                print(f"[{source['id']}] {source['title'] or source['name']} — {location}\n{source['text']}\n")
        except (ProviderError, InputError) as exc:
            print(exc)


if __name__ == "__main__":
    main()
