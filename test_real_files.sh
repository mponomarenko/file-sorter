#!/bin/bash
# Test classifier on real mixed file types from the system
# Creates a temp directory with diverse files and classifies them all

set -euo pipefail

ROUTER="${1:-http://10.0.0.20:8090}"
TEST_DIR="/tmp/file_sorter_real_test"
VENV=".venv/bin/python"

echo "=== Real File Classification Test ==="
echo "Router: $ROUTER"
echo "Test dir: $TEST_DIR"
echo ""

# Create test directory with real files
rm -rf "$TEST_DIR"
mkdir -p "$TEST_DIR"

echo "Creating test files..."

# Copy some real files from the system
# Documents
cp /etc/passwd "$TEST_DIR/" 2>/dev/null || echo "root:x:0:0:root:/root:/bin/bash" > "$TEST_DIR/passwd"
cp /etc/hostname "$TEST_DIR/" 2>/dev/null || echo "test-host" > "$TEST_DIR/hostname"
echo "# This is a test config file\nkey=value" > "$TEST_DIR/config.txt"
echo '{"test": true, "version": "1.0"}' > "$TEST_DIR/package.json"
echo "<html><body><h1>Test</h1></body></html>" > "$TEST_DIR/page.html"

# Code files
echo "#!/usr/bin/env python\nprint('hello')" > "$TEST_DIR/script.py"
echo "console.log('hello');" > "$TEST_DIR/script.js"
echo "int main() { return 0; }" > "$TEST_DIR/main.c"
echo "fn main() {}" > "$TEST_DIR/main.rs"
echo "package main\nfunc main() {}" > "$TEST_DIR/main.go"

# Data files
echo "name,age,city\nAlice,30,NYC\nBob,25,LA" > "$TEST_DIR/data.csv"
echo "[1, 2, 3]\n[4, 5, 6]" > "$TEST_DIR/matrix.json"
echo "key: value\nlist:\n  - item1\n  - item2" > "$TEST_DIR/config.yaml"

# Archives (small text-based)
echo "test" > "$TEST_DIR/test.txt"
tar -czf "$TEST_DIR/archive.tar.gz" "$TEST_DIR/test.txt" 2>/dev/null || true
zip -q "$TEST_DIR/archive.zip" "$TEST_DIR/test.txt" 2>/dev/null || true

# Images (from skimage if available)
if [[ -f .venv/lib/python3.14/site-packages/skimage/data/rocket.jpg ]]; then
    cp .venv/lib/python3.14/site-packages/skimage/data/rocket.jpg "$TEST_DIR/"
fi
if [[ -f .venv/lib/python3.14/site-packages/skimage/data/hubble_deep_field.jpg ]]; then
    cp .venv/lib/python3.14/site-packages/skimage/data/hubble_deep_field.jpg "$TEST_DIR/"
fi

# Create a fake PDF (minimal valid PDF)
cat > "$TEST_DIR/document.pdf" <<'PDF'
%PDF-1.4
1 0 obj
<< /Type /Catalog /Pages 2 0 R >>
endobj
2 0 obj
<< /Type /Pages /Kids [3 0 R] /Count 1 >>
endobj
3 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>
endobj
xref
0 4
0000000000 65535 f 
0000000009 00000 n 
0000000058 00000 n 
0000000115 00000 n 
trailer
<< /Size 4 /Root 1 0 R >>
startxref
179
%%EOF
PDF

# Audio (small WAV)
echo "RIFF....WAVEfmt ....data...." | head -c 100 > "$TEST_DIR/sound.wav"

# Video (skip - too complex to fake)
# Executable (skip - security risk)

echo "Test files created: $(ls -1 "$TEST_DIR" | wc -l)"
ls -lh "$TEST_DIR" | tail -n +2

echo ""
echo "## Classifying with Logprob (gemma3n:e4b)"
echo ""

export CLASSIFIER=manual

$VENV - <<PY
import asyncio
import time
from pathlib import Path
from app.classifiers.logprob import LogprobClassifier

ROUTER = "$ROUTER"
TEST_DIR = Path("$TEST_DIR")

async def main():
    clf = LogprobClassifier(ROUTER, "gemma3n:e4b", "test")
    
    files = sorted(TEST_DIR.iterdir())
    print(f"Classifying {len(files)} files...\n")
    print(f"{'Filename':<25} {'Category':<30} {'Time':<8}")
    print("-" * 70)
    
    times = []
    for f in files:
        t0 = time.perf_counter()
        try:
            # Read first 1KB as sample
            sample = f.read_bytes()[:1024].decode('utf-8', errors='ignore')
            resp = await clf.classify(f.name, str(f), "application/octet-stream", sample, {})
            elapsed = time.perf_counter() - t0
            times.append(elapsed)
            print(f"{f.name:<25} {str(resp.path):<30} {elapsed:.2f}s")
        except Exception as e:
            elapsed = time.perf_counter() - t0
            times.append(elapsed)
            print(f"{f.name:<25} {'ERROR: ' + str(e)[:20]:<30} {elapsed:.2f}s")
    
    await clf.close()
    
    print("\n" + "=" * 70)
    print(f"Total time: {sum(times):.2f}s")
    print(f"Average: {sum(times)/len(times):.2f}s per file")
    print(f"Throughput: {len(files)/sum(times):.1f} files/sec")

asyncio.run(main())
PY

echo ""
echo "## Classifying with Chat (fast)"
echo ""

$VENV - <<PY
import asyncio
import time
from pathlib import Path
from app.classifiers.openai import OpenAIClassifier

ROUTER = "$ROUTER"
TEST_DIR = Path("$TEST_DIR")

async def main():
    clf = OpenAIClassifier(ROUTER, "fast", max_concurrency=1)
    
    files = sorted(TEST_DIR.iterdir())
    print(f"Classifying {len(files)} files...\n")
    print(f"{'Filename':<25} {'Category':<30} {'Time':<8}")
    print("-" * 70)
    
    times = []
    for f in files:
        t0 = time.perf_counter()
        try:
            sample = f.read_bytes()[:1024].decode('utf-8', errors='ignore')
            resp = await clf.classify(f.name, str(f), "application/octet-stream", sample, {})
            elapsed = time.perf_counter() - t0
            times.append(elapsed)
            print(f"{f.name:<25} {str(resp.path):<30} {elapsed:.2f}s")
        except Exception as e:
            elapsed = time.perf_counter() - t0
            times.append(elapsed)
            print(f"{f.name:<25} {'ERROR: ' + str(e)[:20]:<30} {elapsed:.2f}s")
    
    await clf.close()
    
    print("\n" + "=" * 70)
    print(f"Total time: {sum(times):.2f}s")
    print(f"Average: {sum(times)/len(times):.2f}s per file")
    print(f"Throughput: {len(files)/sum(times):.1f} files/sec")

asyncio.run(main())
PY

echo ""
echo "=== Real File Test Complete ==="
echo "Test directory preserved: $TEST_DIR"
