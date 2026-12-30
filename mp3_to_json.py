"""Optional: transcribe course audio into timestamped JSON using Whisper."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("audios"))
    parser.add_argument("--output", type=Path, default=Path("jsons"))
    parser.add_argument("--model", default="small", help="Whisper model (use large-v2 for the original workflow)")
    parser.add_argument("--language", default=None, help="Auto-detect by default; e.g. hi")
    parser.add_argument("--translate", action="store_true", help="Translate speech to English")
    args = parser.parse_args()
    import whisper
    args.input.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    model = whisper.load_model(args.model)
    for index, audio in enumerate(sorted(p for p in args.input.iterdir() if p.suffix.lower() == ".mp3"), 1):
        number, sep, title = audio.stem.partition("_")
        if not sep:
            number, title = str(index), audio.stem
        target = args.output / f"{audio.name}.json"
        if target.exists():
            continue
        result = model.transcribe(str(audio), language=args.language, task="translate" if args.translate else "transcribe")
        chunks = [{"number": number, "title": title, "start": s["start"], "end": s["end"], "text": s["text"]} for s in result["segments"]]
        target.write_text(json.dumps({"chunks": chunks, "text": result["text"]}, ensure_ascii=False), encoding="utf-8")
        print(f"Transcribed {audio.name}")


if __name__ == "__main__":
    main()
