"""Write the Brain lab HTTPS settings outside the versioned source tree."""
import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--expected-host", required=True,
                        help="Exact trusted Vercel deployment hostname")
    parser.add_argument("--device-file", required=True, type=Path)
    parser.add_argument("--protection-file", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (url.scheme != "https" or not url.hostname or
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.vercel\.app", args.expected_host) or
            url.hostname != args.expected_host or
            url.netloc != url.hostname or url.path not in ("", "/") or url.query or url.fragment):
        parser.error("Expected an HTTPS Vercel URL matching the trusted deployment hostname")
    device = args.device_file.read_text(encoding="ascii").strip()
    protection = args.protection_file.read_text(encoding="ascii").strip() if args.protection_file else ""
    if not re.fullmatch("[a-f0-9]{64}", device) or not re.fullmatch("[A-Za-z0-9_-]{0,200}", protection):
        parser.error("Invalid staging credential format")
    args.output.mkdir(parents=True, exist_ok=True)
    header = args.output / "voice_stage_config.hpp"
    header.write_text("#pragma once\n" + "\n".join(
        f"inline constexpr char {name}[] = {json.dumps(value)};"
        for name, value in [("kVoiceOrigin", f"https://{url.hostname}/api/gemini-token"),
                            ("kVoiceDeviceToken", device), ("kVoiceProtection", protection)]
    ) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
