import base64, os, shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.expanduser("~"), "Desktop")

def data_uri(path, mime):
    with open(path, "rb") as f:
        return "data:%s;base64,%s" % (mime, base64.b64encode(f.read()).decode("ascii"))

with open(os.path.join(ROOT, "app.html"), "r", encoding="utf-8") as f:
    html = f.read()

tokens = {
    "img/logo.png": data_uri(os.path.join(ROOT, "img", "logo.png"), "image/png"),
    "img/neck.jpg": data_uri(os.path.join(ROOT, "img", "neck.jpg"), "image/jpeg"),
    "img/cat.jpg": data_uri(os.path.join(ROOT, "img", "cat.jpg"), "image/jpeg"),
    "img/plank.jpg": data_uri(os.path.join(ROOT, "img", "plank.jpg"), "image/jpeg"),
}

for k, v in tokens.items():
    html = html.replace(k, v)

# three.js вшиваем прямо в HTML: приложению не нужен интернет
three_path = os.path.join(ROOT, "vendor", "three.min.js")
if os.path.isfile(three_path):
    with open(three_path, "r", encoding="utf-8") as f:
        three_js = f.read()
    html = html.replace(
        '<script src="vendor/three.min.js"></script>',
        "<script>\n" + three_js + "\n</script>",
    )

local_out = os.path.join(ROOT, "SmartSpine.html")
with open(local_out, "w", encoding="utf-8") as f:
    f.write(html)

desktop_out = os.path.join(OUT_DIR, "SmartSpine.html")
with open(desktop_out, "w", encoding="utf-8") as f:
    f.write(html)

# Копия для Electron-приложения
app_out = os.path.join(ROOT, "desktop", "app", "index.html")
if os.path.isdir(os.path.dirname(app_out)):
    with open(app_out, "w", encoding="utf-8") as f:
        f.write(html)

installed_out = os.path.join(os.environ.get("LOCALAPPDATA", ""), "SmartSpine", "app", "index.html")
if os.path.isdir(os.path.dirname(installed_out)):
    with open(installed_out, "w", encoding="utf-8") as f:
        f.write(html)

shutil.copyfile(os.path.join(ROOT, "SmartSpine.ico"), os.path.join(OUT_DIR, "SmartSpine.ico"))

print("built:", desktop_out, len(html), "bytes")
