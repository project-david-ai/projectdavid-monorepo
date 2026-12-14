"""Guest programs for the compatibility matrix and the workload benchmarks.

Every compatibility case prints ``OK`` as its last line when it works. Every
workload prints one ``RESULT {json}`` line with its own timings, measured inside
the sandbox, so the host can separate start-up cost from run cost.
"""

COMPAT = {
    "stdlib": """
import json, re, math, datetime, collections, itertools, random, statistics, decimal, fractions
data = [random.random() for _ in range(1000)]
assert abs(statistics.mean(data) - 0.5) < 0.1
assert decimal.Decimal("1.10") + decimal.Decimal("2.20") == decimal.Decimal("3.30")
assert json.loads(json.dumps({"a": [1, 2, 3]}))["a"][2] == 3
print("OK")
""",
    "locale_time_unicode": """
import datetime, time, locale, zoneinfo, io
print(datetime.datetime.now(datetime.timezone.utc).year >= 2026)
print(zoneinfo.ZoneInfo("Europe/London").key)
open("unicode.txt", "w", encoding="utf-8").write("héllo wörld \\u2713")
assert open("unicode.txt", encoding="utf-8").read().endswith("\\u2713")
print("héllo")
print("OK")
""",
    "numpy": """
import numpy as np
a = np.random.default_rng(1).normal(size=(300, 300))
b = a @ a.T
assert b.shape == (300, 300)
assert np.allclose(np.fft.ifft(np.fft.fft(a[0])).real, a[0])
assert np.linalg.eigvalsh(b).min() > -1e-6
print("OK")
""",
    "pandas": """
import pandas as pd, numpy as np
df = pd.DataFrame({"g": list("abcabc"), "v": range(6)})
out = df.groupby("g").v.sum()
assert out.to_dict() == {"a": 3, "b": 5, "c": 7}
df.to_csv("t.csv", index=False)
assert len(pd.read_csv("t.csv")) == 6
print(df.pivot_table(index="g", values="v", aggfunc="mean").shape)
print("OK")
""",
    "matplotlib_png": """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
ax.plot([1, 2, 3], [1, 4, 9], label="x")
ax.legend()
fig.savefig("plot.png", dpi=80)
assert open("plot.png", "rb").read(8) == b"\\x89PNG\\r\\n\\x1a\\n"
fig.savefig("plot.svg"); fig.savefig("plot.pdf")
print("OK")
""",
    "seaborn": """
import matplotlib
matplotlib.use("Agg")
import seaborn as sns, pandas as pd, numpy as np
df = pd.DataFrame(np.random.default_rng(0).normal(size=(200, 3)), columns=list("abc"))
ax = sns.heatmap(df.corr(), annot=True)
ax.figure.savefig("heat.png")
sns.histplot(df["a"]).figure.savefig("hist.png")
print("OK")
""",
    "scipy": """
import numpy as np
from scipy import stats, optimize
x = np.linspace(0, 1, 50)
y = 3 * x + 1 + np.random.default_rng(0).normal(scale=0.01, size=50)
slope = stats.linregress(x, y).slope
popt, _ = optimize.curve_fit(lambda t, a, b: a * t + b, x, y)
assert abs(slope - 3) < 0.1 and abs(popt[0] - 3) < 0.1
print("OK")
""",
    "sklearn": """
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LinearRegression
rng = np.random.default_rng(0)
X = rng.normal(size=(300, 4)); y = (X[:, 0] > 0).astype(int)
assert RandomForestClassifier(n_estimators=20, random_state=0).fit(X, y).score(X, y) > 0.9
assert LinearRegression().fit(X, X[:, 1]).score(X, X[:, 1]) > 0.99
print("OK")
""",
    "sklearn_parallel": """
import numpy as np
from sklearn.ensemble import RandomForestClassifier
rng = np.random.default_rng(0)
X = rng.normal(size=(300, 4)); y = (X[:, 0] > 0).astype(int)
assert RandomForestClassifier(n_estimators=20, n_jobs=2, random_state=0).fit(X, y).score(X, y) > 0.9
print("OK")
""",
    "openpyxl": """
import openpyxl
from openpyxl.chart import BarChart, Reference
wb = openpyxl.Workbook(); ws = wb.active
for row in [("k", "v"), ("a", 1), ("b", 2), ("c", 3)]:
    ws.append(row)
chart = BarChart(); chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=4), titles_from_data=True)
ws.add_chart(chart, "E2")
wb.save("book.xlsx")
assert openpyxl.load_workbook("book.xlsx").active["B3"].value == 2
print("OK")
""",
    "xlsxwriter": """
import xlsxwriter
wb = xlsxwriter.Workbook("w.xlsx"); ws = wb.add_worksheet()
ws.write_row(0, 0, ["a", "b"]); ws.write_row(1, 0, [1, 2]); wb.close()
import os; assert os.path.getsize("w.xlsx") > 1000
print("OK")
""",
    "python_docx": """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import docx
plt.plot([1, 2, 3]); plt.savefig("fig.png")
d = docx.Document(); d.add_heading("Report", 0); d.add_paragraph("body")
t = d.add_table(rows=2, cols=2); t.cell(0, 0).text = "x"
d.add_picture("fig.png"); d.save("report.docx")
assert docx.Document("report.docx").paragraphs[1].text == "body"
print("OK")
""",
    "python_pptx": """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pptx import Presentation
from pptx.util import Inches
plt.plot([1, 2, 3]); plt.savefig("fig.png")
p = Presentation(); s = p.slides.add_slide(p.slide_layouts[5]); s.shapes.title.text = "T"
s.shapes.add_picture("fig.png", Inches(1), Inches(2)); p.save("deck.pptx")
assert len(Presentation("deck.pptx").slides) == 1
print("OK")
""",
    "pillow": """
from PIL import Image, ImageDraw, ImageFont
im = Image.new("RGB", (200, 100), "white"); d = ImageDraw.Draw(im)
d.text((5, 5), "hi", font=ImageFont.load_default(), fill="black"); d.rectangle((10, 10, 50, 50), outline="red")
im.resize((100, 50)).save("a.png"); im.save("a.jpg")
assert Image.open("a.jpg").size == (200, 100)
print("OK")
""",
    "pdfplumber": """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pdfplumber
fig = plt.figure(); fig.text(0.1, 0.5, "hello pdf"); fig.savefig("doc.pdf")
with pdfplumber.open("doc.pdf") as pdf:
    text = pdf.pages[0].extract_text() or ""
assert "hello" in text, text
print("OK")
""",
    "opencv": """
import cv2, numpy as np
img = (np.random.default_rng(0).random((64, 64, 3)) * 255).astype("uint8")
blur = cv2.GaussianBlur(img, (5, 5), 0)
ok, buf = cv2.imencode(".png", blur)
assert ok and len(buf) > 100
print("OK")
""",
    "lxml": """
from lxml import etree
root = etree.fromstring("<a><b x='1'/><b x='2'/></a>")
assert [e.get("x") for e in root.findall("b")] == ["1", "2"]
print("OK")
""",
    "sqlite": """
import sqlite3
for target in (":memory:", "local.db"):
    c = sqlite3.connect(target); c.execute("create table t(x)"); c.executemany("insert into t values (?)", [(i,) for i in range(1000)])
    c.commit(); assert c.execute("select count(*) from t").fetchone()[0] == 1000; c.close()
print("OK")
""",
    "archives": """
import zipfile, tarfile, gzip, shutil
open("a.txt", "w").write("x" * 1000)
with zipfile.ZipFile("a.zip", "w") as z: z.write("a.txt")
with tarfile.open("a.tgz", "w:gz") as t: t.add("a.txt")
with gzip.open("a.gz", "wb") as g: g.write(b"y" * 1000)
shutil.make_archive("bundle", "zip", ".", ".")
print("OK")
""",
    "multiprocessing_pool": """
import multiprocessing as mp
def sq(x): return x * x
if __name__ == "__main__":
    with mp.Pool(2) as pool:
        assert pool.map(sq, range(10)) == [x * x for x in range(10)]
    print("OK")
""",
    "process_pool_executor": """
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
def sq(x): return x * x
if __name__ == "__main__":
    with ProcessPoolExecutor(2) as ex: assert list(ex.map(sq, range(8))) == [x * x for x in range(8)]
    with ThreadPoolExecutor(4) as ex: assert list(ex.map(sq, range(8))) == [x * x for x in range(8)]
    print("OK")
""",
    "threads_asyncio_signals": """
import asyncio, threading, signal, time
async def main():
    await asyncio.gather(*(asyncio.sleep(0.01) for _ in range(50)))
asyncio.run(main())
hits = []
t = threading.Thread(target=lambda: hits.append(1)); t.start(); t.join()
signal.signal(signal.SIGALRM, lambda *a: hits.append(2)); signal.setitimer(signal.ITIMER_REAL, 0.05); time.sleep(0.2)
assert hits == [1, 2], hits
print("OK")
""",
    "subprocess_children": """
import subprocess, sys
assert subprocess.run(["echo", "hi"], capture_output=True, text=True).stdout.strip() == "hi"
assert subprocess.run([sys.executable, "-c", "print(6*7)"], capture_output=True, text=True).stdout.strip() == "42"
print("OK")
""",
    "ctypes_libc": """
import ctypes, ctypes.util
libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
assert libc.getpid() > 0
print("OK")
""",
    "large_output": """
for i in range(20000):
    print("line", i, "x" * 40)
print("OK")
""",
    "large_file": """
import os
block = os.urandom(1024 * 1024)
with open("big.bin", "wb") as f:
    for _ in range(64): f.write(block)
assert os.path.getsize("big.bin") == 64 * 1024 * 1024
with open("big.bin", "rb") as f:
    assert len(f.read()) == 64 * 1024 * 1024
os.remove("big.bin")
print("OK")
""",
    "cpu_and_limits_introspection": """
import os, resource
assert os.cpu_count() >= 1 and len(os.sched_getaffinity(0)) >= 1
resource.getrlimit(resource.RLIMIT_NOFILE)
print("OK")
""",
}

# What the sandbox must DENY. The case prints "DENIED" when the action failed.
DENIED = {
    "network_dns_and_tcp": """
import socket
try:
    socket.create_connection(("example.com", 80), timeout=3)
    print("ALLOWED")
except OSError:
    print("DENIED")
""",
}

WORKLOADS = {
    "startup_trivial": "pass\n",
    "import_stack": """
import time
t = time.perf_counter()
import numpy, pandas
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import scipy.stats, sklearn.linear_model, seaborn, openpyxl, docx
plt.plot([1, 2]); plt.savefig("p.png")
import json
print("RESULT", json.dumps({"import_s": round(time.perf_counter() - t, 3)}))
""",
    "cpu_python": """
import time, json
t = time.perf_counter(); s = 0
for i in range(15_000_000):
    s += i * i % 7
print("RESULT", json.dumps({"seconds": round(time.perf_counter() - t, 3)}))
""",
    "cpu_numpy": """
import time, json, numpy as np
a = np.random.default_rng(0).normal(size=(1500, 1500))
t = time.perf_counter()
for _ in range(3): a @ a
print("RESULT", json.dumps({"seconds": round(time.perf_counter() - t, 3)}))
""",
    "syscalls_stat": """
import os, time, json
t = time.perf_counter()
for _ in range(200_000): os.stat(".")
print("RESULT", json.dumps({"seconds": round(time.perf_counter() - t, 3)}))
""",
    "files_small": """
import os, time, json
t = time.perf_counter()
for i in range(3000):
    with open("f%d.txt" % i, "w") as f: f.write("x" * 100)
for i in range(3000): os.unlink("f%d.txt" % i)
print("RESULT", json.dumps({"seconds": round(time.perf_counter() - t, 3)}))
""",
    "file_sequential": """
import os, time, json
block = b"0" * (1024 * 1024)
t = time.perf_counter()
with open("seq.bin", "wb") as f:
    for _ in range(256): f.write(block)
w = time.perf_counter() - t
t = time.perf_counter()
with open("seq.bin", "rb") as f:
    while f.read(1024 * 1024): pass
r = time.perf_counter() - t
os.remove("seq.bin")
print("RESULT", json.dumps({"write_mb_s": round(256 / w), "read_mb_s": round(256 / r)}))
""",
    "stdout_lines": """
import time, json, sys
t = time.perf_counter()
for i in range(100_000): print("line", i)
sys.stdout.flush()
print("RESULT", json.dumps({"seconds": round(time.perf_counter() - t, 3)}))
""",
    "process_spawn": """
import subprocess, time, json
t = time.perf_counter()
for _ in range(150): subprocess.run(["true"])
print("RESULT", json.dumps({"seconds": round(time.perf_counter() - t, 3)}))
""",
}

# Held idle after loading numpy, for memory and density measurements.
HOLD = """
import time, numpy
time.sleep(__SECONDS__)
"""
