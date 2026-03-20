"""MatSci Workstation – LAN scientific image generation & PDF insight."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file

# ── Config ──────────────────────────────────────────────────────────────────
PYTHON   = r"C:\Users\29582\AppData\Local\Python\bin\python3.exe"
SCRIPT   = r"C:\Users\29582\.claude\skills\nanobanana-image-generation\scripts\generate_image.py"
API_KEY  = os.getenv("NANOBANANA_API_KEY", "sk-OzxHfqgArhPLvxPoxR6Tg8OBYbszKSN9YrVkkrNTAgR7TKBc")
BASE_URL = "https://vip.aipro.love"
MODEL    = "gemini-3.1-flash-image"

# Claude / OpenAI-compatible endpoint for PDF insight
LLM_BASE_URL = "https://vip.aipro.love/v1"
LLM_MODEL    = "claude-sonnet-4-6"

OUTPUT_DIR = Path(__file__).parent / "outputs"
OUTPUT_DIR.mkdir(exist_ok=True)

app = Flask(__name__)

# ── Routes ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/build-prompt", methods=["POST"])
def build_prompt():
    """Combine material, figure type, render mode, and description into a final prompt."""
    data        = request.get_json()
    material    = data.get("material", "NCM523").strip()
    fig_type    = data.get("fig_type", "机理图")
    render_mode = data.get("render_mode", "3D")
    description = data.get("description", "").strip()
    nature_style = data.get("nature_style", True)

    prefix_map = {
        "机理图":    "Professional scientific mechanism diagram, illustrating synergistic effect,",
        "结构模型":  "High-definition structural model of material particles,",
        "实验流程图": "Clean scientific workflow figure showing synthesis or experimental steps,",
        "数据对比图": "Publication-style data comparison figure with labeled axes and legend,",
    }
    style_map = {
        "3D":   "ultra-high resolution 3D render, Octane style, realistic textures, soft volumetric lighting,",
        "2D":   "flat vector illustration, minimalist, clean lines,",
        "线稿":  "clean academic line art, monochrome, publication schematic style,",
    }

    prefix = prefix_map.get(fig_type, prefix_map["机理图"])
    style  = style_map.get(render_mode, style_map["3D"])
    nature = " Nature/Science journal style," if nature_style else ""
    prompt = f"{prefix} {style} Material: {material}. {description}{nature} dark graphite background, no watermark, no cartoon style, publication quality."
    return jsonify({"prompt": prompt.strip()})


@app.route("/pdf-insight", methods=["POST"])
def pdf_insight():
    """Extract key parameters from scanned PDF using vision AI (pymupdf page rendering)."""
    if "pdf" not in request.files:
        return jsonify({"error": "No PDF uploaded"}), 400

    pdf_bytes = request.files["pdf"].read()

    # Render each page to a PNG image via pymupdf
    try:
        import fitz  # pymupdf
    except ImportError:
        return jsonify({"error": "请先安装 pymupdf: pip install pymupdf"}), 500

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page_images = []
    for i, page in enumerate(doc):
        if i >= 6:  # limit to first 6 pages to stay within token budget
            break
        mat = fitz.Matrix(2.0, 2.0)  # 2x zoom → ~150 dpi
        pix = page.get_pixmap(matrix=mat)
        img_b64 = base64.b64encode(pix.tobytes("png")).decode()
        page_images.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": img_b64,
            }
        })
    doc.close()

    if not page_images:
        return jsonify({"error": "PDF 无法渲染为图片"}), 400

    # Build vision message: images + instruction
    content = page_images + [{
        "type": "text",
        "text": (
            "你是材料科学文献参数提取助手。请仔细阅读以上 PDF 页面图片，"
            "提取所有实验参数，包括但不限于：温度(Temperature)、浓度(Concentration)、"
            "截止电压(Cutoff Voltage)、电流密度(Current Density)、循环圈数(Cycle Number)、"
            "容量(Capacity)、煅烧温度、电解液配方、材料成分(Composition)等。"
            "以 JSON 数组返回，每项格式为 {\"参数\": \"...\", \"数值\": \"...\", \"单位\": \"...\", \"备注\": \"...\"}。"
            "若找不到某参数，不要返回该项。只返回 JSON，不要多余说明。"
        )
    }]

    payload = json.dumps({
        "model": LLM_MODEL,
        "max_tokens": 2048,
        "messages": [{"role": "user", "content": content}],
    }).encode()

    req = urllib.request.Request(
        f"{LLM_BASE_URL}/messages",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-api-key": API_KEY,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read())
        raw = result["content"][0]["text"].strip()
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        params = json.loads(m.group(0)) if m else []
        return jsonify({"params": params})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/generate", methods=["POST"])
def generate():
    data   = request.get_json()
    prompt = data.get("prompt", "").strip()
    ratio  = data.get("ratio", "16:9")
    size   = data.get("size", "2K")

    if not prompt:
        return jsonify({"error": "Prompt is required"}), 400

    tmp_id = uuid.uuid4().hex

    result = subprocess.run(
        [PYTHON, SCRIPT,
         "--base-url", BASE_URL,
         "--api-key", API_KEY,
         "--model", MODEL,
         "--allow-third-party",
         "--aspect-ratio", ratio,
         "--image-size", size,
         "--out-dir", str(OUTPUT_DIR),
         "--prefix", tmp_id,
         prompt],
        capture_output=True, text=True, timeout=300
    )

    if result.returncode != 0:
        err = result.stderr or result.stdout or "Generation failed"
        return jsonify({"error": err}), 500

    # Script prints the output path to stdout
    out_path_str = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    out_path = Path(out_path_str) if out_path_str else None

    # If it's a txt file with base64 data, decode it
    if out_path and out_path.suffix == ".txt" and out_path.exists():
        raw = out_path.read_text(encoding="utf-8").strip()
        m   = re.search(r"data:image/(\w+);base64,(.+)", raw, re.DOTALL)
        if not m:
            return jsonify({"error": "No image data in API response"}), 500
        ext       = m.group(1)
        img_bytes = base64.b64decode(m.group(2).strip())
        filename  = f"{tmp_id}.{ext}"
        (OUTPUT_DIR / filename).write_bytes(img_bytes)
        out_path.unlink()
    elif out_path and out_path.exists():
        filename = out_path.name
        img_bytes = out_path.read_bytes()
    else:
        return jsonify({"error": "No output file found. " + (result.stderr or result.stdout or "")}), 500

    return jsonify({
        "id":       tmp_id,
        "filename": filename,
        "size_kb":  len(img_bytes) // 1024,
        "prompt":   prompt,
        "ratio":    ratio,
    })


@app.route("/image/<filename>")
def get_image(filename):
    path = OUTPUT_DIR / filename
    if not path.exists() or ".." in filename:
        return "Not found", 404
    return send_file(path)


@app.route("/download/<filename>")
def download(filename):
    path = OUTPUT_DIR / filename
    if not path.exists() or ".." in filename:
        return "Not found", 404
    return send_file(path, as_attachment=True, download_name=filename)


@app.route("/history")
def history():
    files = []
    for pat in ("*.jpeg", "*.jpg", "*.png"):
        files += list(OUTPUT_DIR.glob(pat))
    files = sorted(files, key=os.path.getmtime, reverse=True)
    items = [{"filename": f.name, "size_kb": f.stat().st_size // 1024,
              "mtime": f.stat().st_mtime} for f in files[:50]]
    return jsonify(items)


if __name__ == "__main__":
    import socket
    ip = socket.gethostbyname(socket.gethostname())
    print(f"\n  课题组成员访问地址: http://{ip}:5000\n")
    app.run(host="0.0.0.0", port=5000, debug=False)
