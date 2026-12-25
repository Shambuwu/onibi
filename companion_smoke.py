"""Bound the actual packaged/installed GUI self-test in Windows CI."""
import json
from pathlib import Path
import subprocess
import sys

def main():
    result = subprocess.run([str(Path(sys.argv[1]).resolve()), "companion-self-test"],
                            capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError(f"Native companion failed: {result.stdout} {result.stderr}")
    payload = json.loads(result.stdout)
    assert payload["status"] == "pass"
    assert payload["fixture"] == "synthetic-native-window"
    assert payload["poses"] == 4
    assert payload["live_verified"] is False
    assert payload["read_bytes"] == 0
    print("Native companion window self-test passed")

if __name__ == "__main__":
    main()
