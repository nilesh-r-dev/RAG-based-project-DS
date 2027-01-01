"""Optional: convert local course videos into MP3 files for Whisper."""
import argparse
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("videos"))
    parser.add_argument("--output", type=Path, default=Path("audios"))
    args = parser.parse_args()
    args.input.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in args.input.iterdir() if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov", ".avi"))
    for index, file in enumerate(files, 1):
        match = re.search(r"#(\d+)", file.stem)
        number = match.group(1) if match else str(index)
        name = file.stem.split(" ｜ ")[0]
        output = args.output / f"{number}_{name}.mp3"
        if output.exists():
            print(f"Skipping {output.name} (already exists)")
            continue
        subprocess.run(["ffmpeg", "-n", "-i", str(file), "-vn", str(output)], check=True)
    print(f"Processed {len(files)} video(s).")


if __name__ == "__main__":
    main()
