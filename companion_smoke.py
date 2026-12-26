"""Bound the actual packaged/installed GUI self-test in Windows CI."""
import json
from pathlib import Path
import subprocess
import sys

def main():
    for args,fixture in ((["companion-self-test"],"synthetic-native-window"),
                         (["companion-capture-self-test"],"manual-capture-native-window"),
                         (["companion-capture-self-test","--capture-bundle"],"manual-capture-bundle-native-window")):
        result = subprocess.run([str(Path(sys.argv[1]).resolve()), *args],
                                capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise RuntimeError(f"Native companion failed: {result.stdout} {result.stderr}")
        payload = json.loads(result.stdout)
        assert payload["status"] == "pass"
        assert payload["fixture"] == fixture
        assert payload["poses"] == 4
        assert payload["live_verified"] is False
        assert payload["read_bytes"] == 0
        print(f"Native companion {fixture} self-test passed")

if __name__ == "__main__":
    main()
