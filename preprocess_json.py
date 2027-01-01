"""Index existing Whisper JSON transcripts (or PDFs) in the Gemini/SQLite store."""
import argparse
from pathlib import Path

from teach_buddy.config import Settings
from teach_buddy.database import Database
from teach_buddy.gemini import Gemini, ProviderError
from teach_buddy.ingest import InputError
from teach_buddy.rag import RAG


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, help="PDFs, transcript JSON files or directories (default: jsons/)")
    args = parser.parse_args()
    settings = Settings.from_env()
    if settings.mode != "local":
        raise SystemExit("This CLI is for local SQLite mode only. Use the authenticated web app for cloud documents.")
    db = Database(settings)
    db.initialize()
    rag = RAG(settings, db, Gemini(settings))
    failed = False
    for path in args.paths or [Path("jsons")]:
        candidates = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in (".pdf", ".json")) if path.is_dir() else [path]
        if not candidates:
            print(f"{path}: no PDF or JSON files found")
            failed = True
        for file in candidates:
            try:
                if file.stat().st_size > settings.max_file_bytes:
                    raise InputError("File exceeds upload limit.")
                result = rag.ingest(file.name, file.read_bytes())
                print(f"{file}: {'already indexed' if result['duplicate'] else 'indexed'} ({result['document']['chunk_count']} chunks)")
            except (OSError, InputError, ProviderError) as exc:
                print(f"{file}: {exc}")
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
