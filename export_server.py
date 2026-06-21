import os
import re
import sys
import uuid
import json
import shutil
import tempfile
import threading
import time
import subprocess
import http.server
import socketserver
from flask import Flask, request, jsonify, send_from_directory, Response
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# Use workspace relative temp folder as per requirements
WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_DIR = os.path.join(WORKSPACE_DIR, ".export_temp")
os.makedirs(TEMP_DIR, exist_ok=True)

# Dictionary to store export task status
tasks = {}

def start_temp_server():
    """Starts a background HTTP server for the workspace folder to bypass CORS in Chromium."""
    port = 8001
    while port < 8100:
        try:
            class Handler(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, directory=WORKSPACE_DIR, **kwargs)
                def log_message(self, format, *args):
                    pass # Suppress logging
            
            # Allow address reuse
            socketserver.TCPServer.allow_reuse_address = True
            httpd = socketserver.TCPServer(("127.0.0.1", port), Handler)
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            print(f"Background HTTP server started at http://127.0.0.1:{port}")
            return port
        except Exception as e:
            print(f"Port {port} busy, trying next. Error: {e}")
            port += 1
    raise RuntimeError("Could not find an open port for local server")

# Start background server
HTTP_PORT = start_temp_server()

@app.route('/ping', methods=['GET'])
def ping():
    return "pong"

@app.route('/status/<task_id>', methods=['GET'])
def status(task_id):
    if task_id not in tasks:
        return jsonify({"error": "Task not found"}), 404
    return jsonify(tasks[task_id])

@app.route('/download/<task_id>', methods=['GET'])
def download(task_id):
    if task_id not in tasks:
        return jsonify({"error": "Task not found"}), 404
    
    task_dir = os.path.join(TEMP_DIR, task_id)
    output_file = os.path.join(task_dir, "output.mp4")
    if not os.path.exists(output_file):
        return jsonify({"error": "Video not ready or compilation failed"}), 404
    
    # We serve the file
    response = send_from_directory(task_dir, "output.mp4", as_attachment=True, download_name=f"export_{task_id}.mp4")
    
    # Cleanup task files after request finishes in a separate thread
    def cleanup():
        time.sleep(5) # Give it some time to transfer the file
        try:
            shutil.rmtree(task_dir)
            tasks.pop(task_id, None)
            print(f"Cleaned up files for task {task_id}")
        except Exception as e:
            print(f"Error cleaning up task {task_id}: {e}")
            
    threading.Thread(target=cleanup, daemon=True).start()
    return response

@app.route('/export', methods=['POST'])
def export():
    try:
        # Create a unique task ID
        task_id = str(uuid.uuid4())
        task_dir = os.path.join(TEMP_DIR, task_id)
        os.makedirs(task_dir, exist_ok=True)
        
        # Save request files
        audio_file = request.files.get('audio')
        if not audio_file:
            return jsonify({"error": "No audio file provided"}), 400
        
        audio_path = os.path.join(task_dir, "audio.mp3")
        audio_file.save(audio_path)
        
        cover_file = request.files.get('cover')
        cover_src = ""
        cover_class = "on"
        cover_ph_class = "off"
        
        if cover_file:
            cover_path = os.path.join(task_dir, "cover.png")
            cover_file.save(cover_path)
            cover_src = "cover.png"
        else:
            cover_class = ""
            cover_ph_class = ""
        
        # Parse arguments
        title = request.form.get('title', 'Unknown Title')
        artist = request.form.get('artist', 'Unknown Artist')
        start_t = float(request.form.get('startT', 0))
        end_t = float(request.form.get('endT', 30))
        aspect = request.form.get('aspect', '16:9')
        resolution = request.form.get('resolution', '1080p')
        fps = int(request.form.get('fps', 30))
        fade_in = float(request.form.get('fadeIn', 2))
        fade_out = float(request.form.get('fadeOut', 2))
        speed = float(request.form.get('speed', 1.0))
        
        duration = end_t - start_t
        duration_m = int(duration // 60)
        duration_s = int(duration % 60)
        duration_text = f"{duration_m}:{duration_s:02d}"
        
        # Initialize task status
        tasks[task_id] = {
            "progress": 0,
            "status": "Menyiapkan render...",
            "done": False,
            "error": None
        }
        
        # Generate render.html in task directory
        generate_render_html(task_dir, title, artist, duration_text, start_t, end_t, fps, cover_src, cover_class, cover_ph_class, aspect)
        
        # Run rendering in background thread
        t = threading.Thread(
            target=run_export, 
            args=(task_id, task_dir, start_t, end_t, fps, aspect, fade_in, fade_out, speed, resolution)
        )
        t.start()
        
        return jsonify({"task_id": task_id})
        
    except Exception as e:
        print(f"Error starting export: {e}")
        return jsonify({"error": str(e)}), 500

def generate_render_html(task_dir, title, artist, duration_text, start_t, end_t, fps, cover_src, cover_class, cover_ph_class, aspect):
    # Read stylesheet from index.html
    index_path = os.path.join(WORKSPACE_DIR, "index.html")
    with open(index_path, "r", encoding="utf-8") as f:
        html = f.read()
    
    style_match = re.search(r'<style>(.*?)</style>', html, re.DOTALL)
    css_content = style_match.group(1) if style_match else ""
    
    # Custom adjustments for card centering
    custom_css = """
    * {
      transition: none !important;
      animation-delay: 0s !important;
    }
    .ambient-blob.a1, .ambient-blob.a2, .ambient-blob.a3 {
      animation: none !important;
    }
    body {
      margin: 0;
      padding: 0;
      width: 100vw;
      height: 100vh;
      overflow: hidden;
      background: var(--bg, #050508);
      display: flex;
      align-items: center;
      justify-content: center;
    }
    #playerSection {
      display: block !important;
      margin: 0 !important;
      padding: 0 !important;
      width: 100vw !important;
      height: 100vh !important;
      max-width: none !important;
      max-height: none !important;
      box-sizing: border-box !important;
      animation: none !important;
      transform: none !important;
      opacity: 1 !important;
    }
    .btn-edit-text, .cover-edit-icon, #btnCloseExportModal, #btnOpenExport, .footer, header {
      display: none !important;
    }
    .ambient-blob {
      mix-blend-mode: normal !important;
      filter: blur(140px) !important;
      opacity: 0.95 !important;
    }
    .player-card {
      animation: none !important;
      transform: none !important;
      transition: none !important;
      margin: 0 !important;
      width: 100% !important;
      height: 100% !important;
      max-width: none !important;
      max-height: none !important;
      box-sizing: border-box !important;
      box-shadow: none !important;
      border: none !important;
    }
    .dot {
      animation: none !important;
    }
    """
    
    if aspect == "9:16":
        custom_css += """
        .player-card {
          display: flex !important;
          flex-direction: column !important;
          justify-content: space-between !important;
          align-items: stretch !important;
          padding: 80px 60px !important;
          border-radius: 0 !important;
        }
        .cover-wrap {
          width: 100% !important;
          height: auto !important;
          aspect-ratio: 1 / 1 !important;
          max-width: 800px !important;
          max-height: 800px !important;
          border-radius: 40px !important;
          margin: 0 auto !important;
          box-shadow: 0 40px 80px rgba(0, 0, 0, 0.6) !important;
        }
        .np-info {
          display: flex !important;
          flex-direction: column !important;
          justify-content: flex-end !important;
          flex: 1 !important;
          margin-top: 40px !important;
          gap: 20px !important;
        }
        .np-badge {
          display: inline-flex !important;
          align-items: center !important;
          gap: 6px !important;
          font-size: 14px !important;
          font-weight: 600 !important;
          text-transform: uppercase !important;
          letter-spacing: 1.5px !important;
          color: var(--text-muted) !important;
          background: none !important;
          border: none !important;
          padding: 0 !important;
          margin: 0 0 12px 0 !important;
          backdrop-filter: none !important;
          -webkit-backdrop-filter: none !important;
        }
        .np-title {
          font-size: 56px !important;
          margin-bottom: 8px !important;
          line-height: 1.1 !important;
          text-align: left !important;
        }
        .np-artist {
          font-size: 26px !important;
          margin-bottom: 20px !important;
          text-align: left !important;
        }
        .visualizer-wrap {
          height: 100px !important;
          border-radius: 24px !important;
          margin-bottom: 16px !important;
        }
        .time-row {
          font-size: 18px !important;
          margin-bottom: 24px !important;
        }
        .controls {
          display: flex !important;
          flex-direction: column !important;
          align-items: center !important;
          width: 100% !important;
          gap: 28px !important;
        }
        .controls-row {
          display: flex !important;
          align-items: center !important;
          justify-content: center !important;
          width: 100% !important;
          gap: 32px !important;
        }
        .btn-play {
          width: 84px !important;
          height: 84px !important;
        }
        .btn-play svg {
          width: 32px !important;
          height: 32px !important;
        }
        .btn-ctrl {
          width: 60px !important;
          height: 60px !important;
        }
        .btn-ctrl ion-icon {
          font-size: 28px !important;
        }
        .btn-settings {
          width: 52px !important;
          height: 52px !important;
        }
        .btn-settings ion-icon {
          font-size: 24px !important;
        }
        .vol-row {
          width: 100% !important;
          padding: 10px 20px !important;
          box-sizing: border-box !important;
        }
        .vol-row input[type='range'].vol-slider {
          flex: 1 !important;
          height: 6px !important;
        }
        .vol-icon {
          font-size: 22px !important;
        }
        """
    else:
        custom_css += """
        .player-card {
          display: grid !important;
          grid-template-columns: 480px 1fr !important;
          gap: 60px !important;
          padding: 80px 80px !important;
          align-items: center !important;
          border-radius: 0 !important;
        }
        .cover-wrap {
          width: 480px !important;
          height: 480px !important;
          border-radius: 36px !important;
          box-shadow: 0 30px 60px rgba(0, 0, 0, 0.6) !important;
        }
        .np-info {
          display: flex !important;
          flex-direction: column !important;
          justify-content: center !important;
          height: 100% !important;
          gap: 20px !important;
        }
        .np-badge {
          display: inline-flex !important;
          align-items: center !important;
          gap: 6px !important;
          font-size: 14px !important;
          font-weight: 600 !important;
          text-transform: uppercase !important;
          letter-spacing: 1.5px !important;
          color: var(--text-muted) !important;
          background: none !important;
          border: none !important;
          padding: 0 !important;
          margin: 0 0 12px 0 !important;
          backdrop-filter: none !important;
          -webkit-backdrop-filter: none !important;
        }
        .np-title {
          font-size: 56px !important;
          margin-bottom: 8px !important;
          line-height: 1.1 !important;
        }
        .np-artist {
          font-size: 26px !important;
          margin-bottom: 24px !important;
        }
        .visualizer-wrap {
          height: 90px !important;
          border-radius: 24px !important;
          margin-bottom: 20px !important;
        }
        .time-row {
          font-size: 18px !important;
          margin-bottom: 24px !important;
        }
        .controls {
          gap: 24px !important;
        }
        .controls-row {
          gap: 16px !important;
        }
        .btn-play {
          width: 76px !important;
          height: 76px !important;
        }
        .btn-play svg {
          width: 28px !important;
          height: 28px !important;
        }
        .btn-ctrl {
          width: 54px !important;
          height: 54px !important;
        }
        .btn-ctrl ion-icon {
          font-size: 26px !important;
        }
        .btn-settings {
          width: 48px !important;
          height: 48px !important;
        }
        .btn-settings ion-icon {
          font-size: 22px !important;
        }
        .vol-row {
          padding: 8px 18px !important;
        }
        .vol-row input[type='range'].vol-slider {
          width: 140px !important;
          height: 6px !important;
        }
        .vol-icon {
          font-size: 20px !important;
        }
        """
    
    render_html_template = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <link href="https://fonts.googleapis.com/css2?family=Syne:wght@400;600;700;800&family=DM+Sans:ital,wght@0,300;0,400;0,500;1,300&display=swap" rel="stylesheet" />
  <script type="module" src="https://unpkg.com/ionicons@7.1.0/dist/ionicons/ionicons.esm.js"></script>
  <script nomodule src="https://unpkg.com/ionicons@7.1.0/dist/ionicons/ionicons.js"></script>
  <style>
    {css_content}
    {custom_css}
  </style>
</head>
<body>
  <div class="ambient">
    <div class="ambient-blob a1 on" id="amb1"></div>
    <div class="ambient-blob a2 on" id="amb2"></div>
    <div class="ambient-blob a3 on" id="amb3"></div>
  </div>

  <div id="playerSection" class="player-section visible">
    <div class="player-card playing" id="playerCard">
      <div class="cover-wrap" id="coverWrap">
        <img id="coverImg" alt="cover" class="{cover_class}" src="{cover_src}" />
        <div class="cover-ph {cover_ph_class}" id="coverPh">
          <svg viewBox="0 0 24 24" fill="currentColor" width="64" height="64" style="margin:auto"><path d="M12 3v10.55c-.59-.34-1.27-.55-2-.55-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4V7h4V3h-6z"/></svg>
        </div>
      </div>
      <div class="np-info">
        <div class="np-badge"><span class="dot"></span> Now Playing</div>
        <div class="np-title-container">
          <div class="np-title" id="npTitle">
            <span class="np-title-text">{title}</span>
          </div>
        </div>
        <div class="np-artist-container">
          <div class="np-artist" id="npArtist">{artist}</div>
        </div>
        <div class="visualizer-wrap">
          <canvas id="visCanvas" style="width: 100%; height: 100%; display: block;"></canvas>
        </div>
        <div class="time-row">
          <span id="timeCur">0:00</span>
          <span id="timeTotal">{duration_text}</span>
        </div>
        <div class="controls">
          <div class="controls-row">
            <button class="btn-ctrl">
              <ion-icon name="play-skip-back" style="font-size: 22px;"></ion-icon>
            </button>
            <button class="btn-play">
              <svg id="iPause" width="22" height="22" viewBox="0 0 24 24" fill="currentColor">
                <path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z" />
              </svg>
            </button>
            <button class="btn-ctrl">
              <ion-icon name="play-skip-forward" style="font-size: 22px;"></ion-icon>
            </button>
            <button class="btn-settings">
              <ion-icon name="settings-outline"></ion-icon>
            </button>
          </div>
          <div class="vol-row">
            <ion-icon name="volume-low-outline" class="vol-icon" id="volLow"></ion-icon>
            <input type="range" class="vol-slider" min="0" max="1" step="0.05" value="0.8" style="background: linear-gradient(to right, var(--text) 80%, rgba(255,255,255,0.1) 80%);" />
            <ion-icon name="volume-medium-outline" class="vol-icon" id="volMedium"></ion-icon>
          </div>
        </div>
      </div>
    </div>
  </div>

  <script>
    const startT = {start_t};
    const endT = {end_t};
    const fps = {fps};
    const duration = endT - startT;
    const totalFrames = Math.ceil(duration * fps);
    const canvasHeight = 64;

    let audioBuffer = null;
    window.renderReady = false;

    function fmt(s) {{
      if (!s || isNaN(s)) return '0:00';
      return Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');
    }}

    function resetBackground() {{
      document.documentElement.style.removeProperty('--bg');
      document.documentElement.style.removeProperty('--bg2');
      ['amb1', 'amb2', 'amb3'].forEach(id => {{
        const el = document.getElementById(id);
        if (el) el.style.background = 'rgba(200,169,110,0.45)';
      }});
    }}

    function setAmbient(imgEl) {{
      try {{
        const c = document.createElement('canvas');
        c.width = c.height = 16;
        const x = c.getContext('2d');
        x.drawImage(imgEl, 0, 0, 16, 16);
        const d = x.getImageData(0, 0, 16, 16).data;
        let r = 0, g = 0, b = 0, n = 0;
        for (let i = 0; i < d.length; i += 4) {{
          r += d[i];
          g += d[i + 1];
          b += d[i + 2];
          n++;
        }}
        const avgR = r / n;
        const avgG = g / n;
        const avgB = b / n;

        const darkR = Math.max(5, Math.round(avgR * 0.08));
        const darkG = Math.max(5, Math.round(avgG * 0.08));
        const darkB = Math.max(8, Math.round(avgB * 0.1));
        const bgCol = `rgb(${{darkR}}, ${{darkG}}, ${{darkB}})`;

        const darkR2 = Math.max(8, Math.round(avgR * 0.12));
        const darkG2 = Math.max(8, Math.round(avgG * 0.12));
        const darkB2 = Math.max(12, Math.round(avgB * 0.15));
        const bgCol2 = `rgb(${{darkR2}}, ${{darkG2}}, ${{darkB2}})`;

        document.documentElement.style.setProperty('--bg', bgCol);
        document.documentElement.style.setProperty('--bg2', bgCol2);

        const col = `rgba(${{Math.floor(Math.min(avgR * 1.5, 255))}},${{Math.floor(Math.min(avgG * 1.5, 255))}},${{Math.floor(Math.min(avgB * 1.5, 255))}}`;
        const amb1 = document.getElementById('amb1');
        const amb2 = document.getElementById('amb2');
        const amb3 = document.getElementById('amb3');
        if (amb1) amb1.style.background = col + ', 0.6)';
        if (amb2) amb2.style.background = col + ', 0.45)';
        if (amb3) amb3.style.background = col + ', 0.35)';
      }} catch (e) {{
        console.error('setAmbient error:', e);
        resetBackground();
      }}
      ['amb1', 'amb2', 'amb3'].forEach(id => {{
        const el = document.getElementById(id);
        if (el) el.classList.add('on');
      }});
    }}

    async function init() {{
      try {{
        // Wait for cover image to load and set ambient colors
        const img = document.getElementById('coverImg');
        if (img && img.src && !img.src.endsWith('none') && img.src !== "" && !img.src.includes('cover_placeholder')) {{
          await new Promise((resolve) => {{
            if (img.complete) {{
              setAmbient(img);
              resolve();
            }} else {{
              img.onload = () => {{
                setAmbient(img);
                resolve();
              }};
              img.onerror = () => {{
                resetBackground();
                resolve();
              }};
            }}
          }});
        }} else {{
          resetBackground();
        }}

        const audioCtx = new OfflineAudioContext(1, 1, 44100);
        const response = await fetch('audio.mp3');
        const arrayBuffer = await response.arrayBuffer();
        audioBuffer = await audioCtx.decodeAudioData(arrayBuffer);
        
        precalculateAllFrames();
        window.renderReady = true;
      }} catch (e) {{
        console.error('Error in init:', e);
        window.renderError = e.message || String(e);
      }}
    }}

    function fft(re, im) {{
      const n = re.length;
      if (n <= 1) return;
      const reEven = new Float32Array(n / 2);
      const imEven = new Float32Array(n / 2);
      const reOdd = new Float32Array(n / 2);
      const imOdd = new Float32Array(n / 2);
      for (let i = 0; i < n / 2; i++) {{
        reEven[i] = re[2 * i];
        imEven[i] = im[2 * i];
        reOdd[i] = re[2 * i + 1];
        imOdd[i] = im[2 * i + 1];
      }}
      fft(reEven, imEven);
      fft(reOdd, imOdd);
      for (let k = 0; k < n / 2; k++) {{
        const theta = -2 * Math.PI * k / n;
        const cos = Math.cos(theta);
        const sin = Math.sin(theta);
        const tRe = reOdd[k] * cos - imOdd[k] * sin;
        const tIm = reOdd[k] * sin + imOdd[k] * cos;
        re[k] = reEven[k] + tRe;
        im[k] = imEven[k] + tIm;
        re[k + n / 2] = reEven[k] - tRe;
        im[k + n / 2] = imEven[k] - tIm;
      }}
    }}

    function getFrequencyData(time) {{
      const fftSize = 256;
      const sampleRate = audioBuffer.sampleRate;
      const centerSample = Math.floor(time * sampleRate);
      const channelData = audioBuffer.getChannelData(0);
      const re = new Float32Array(fftSize);
      const im = new Float32Array(fftSize);
      
      const start = centerSample - fftSize / 2;
      for (let i = 0; i < fftSize; i++) {{
        const idx = start + i;
        if (idx >= 0 && idx < channelData.length) {{
          const windowVal = 0.5 * (1 - Math.cos((2 * Math.PI * i) / (fftSize - 1)));
          re[i] = channelData[idx] * windowVal;
        }} else {{
          re[i] = 0;
        }}
        im[i] = 0;
      }}
      
      fft(re, im);
      
      const numBins = fftSize / 2;
      const mag = new Float32Array(numBins);
      for (let i = 0; i < numBins; i++) {{
        const amp = Math.sqrt(re[i]*re[i] + im[i]*im[i]) / fftSize;
        const db = amp > 0 ? 20 * Math.log10(amp) : -100;
        let byteVal = 255 * (db - (-100)) / ((-30) - (-100));
        byteVal = Math.max(0, Math.min(255, byteVal));
        mag[i] = byteVal;
      }}
      return mag;
    }}

    const visualLevels = new Array(72).fill(3);
    window.precalculatedFrames = [];

    function precalculateAllFrames() {{
      const rawData = audioBuffer.getChannelData(0);
      const samplesPerBin = Math.floor(rawData.length / 72);
      const peaks = [];
      for (let j = 0; j < 72; j++) {{
        let start = j * samplesPerBin;
        let end = start + samplesPerBin;
        let max = 0;
        for (let k = start; k < end; k++) {{
          const val = Math.abs(rawData[k]);
          if (val > max) max = val;
        }}
        peaks.push(max);
      }}
      const maxPeak = Math.max(...peaks);
      const waveform = maxPeak > 0 ? peaks.map(p => Math.max(0.08, p / maxPeak)) : new Array(72).fill(0.15);

      const smoothingFactor = fps === 60 ? 0.14 : 0.22;
      for (let i = 0; i < totalFrames; i++) {{
        const time = startT + i / fps;
        const buf = getFrequencyData(time);
        const usableLength = Math.floor(buf.length * 0.65);
        
        const targetLevels = new Array(72).fill(3);
        for (let j = 0; j < 72; j++) {{
          const baseHeight = waveform[j] * (canvasHeight - 12);
          const rawVal = buf[Math.floor((j * usableLength) / 72)] / 255;
          targetLevels[j] = Math.max(4, baseHeight * (0.4 + 0.8 * Math.pow(rawVal, 1.2)) + rawVal * 8);
        }}
        
        for (let j = 0; j < 72; j++) {{
          visualLevels[j] += (targetLevels[j] - visualLevels[j]) * smoothingFactor;
        }}
        
        window.precalculatedFrames.push({{
          time: time,
          levels: Array.from(visualLevels)
        }});
      }}
    }}

    window.setFrame = function(frameIndex) {{
      const frame = window.precalculatedFrames[frameIndex];
      if (!frame) return;
      
      document.getElementById('timeCur').textContent = fmt(frame.time);
      
      const canvas = document.getElementById('visCanvas');
      const cx = canvas.getContext('2d');
      const dpr = window.devicePixelRatio || 2;
      
      canvas.width = canvas.clientWidth * dpr;
      canvas.height = canvas.clientHeight * dpr;
      
      const W = canvas.width;
      const H = canvas.height;
      
      cx.clearRect(0, 0, W, H);
      cx.save();
      cx.scale(dpr, dpr);
      
      const W_style = canvas.clientWidth;
      const H_style = canvas.clientHeight;
      
      const bars = 72;
      const gap = 2;
      const bw = (W_style - gap * (bars - 1)) / bars;
      
      const prog = (frame.time - startT) / duration;
      const filledBars = Math.floor(prog * bars);
      
      for (let j = 0; j < bars; j++) {{
        const h = frame.levels[j] / dpr;
        const played = j < filledBars;
        
        if (played) {{
          const g = cx.createLinearGradient(0, (H_style - h) / 2, 0, (H_style + h) / 2);
          g.addColorStop(0, '#f5dfa8');
          g.addColorStop(1, '#c8a96e');
          cx.fillStyle = g;
        }} else {{
          const alpha = 0.12 + (h / (H_style - 4)) * 0.28;
          cx.fillStyle = `rgba(200,169,110,${{alpha}})`;
        }}
        
        cx.beginPath();
        cx.roundRect((bw + gap) * j, (H_style - h) / 2, bw, h, 2);
        cx.fill();
      }}
      
      if (duration > 0) {{
        const x = prog * W_style;
        const grad = cx.createLinearGradient(x - 8, 0, x + 8, 0);
        grad.addColorStop(0, 'rgba(200, 169, 110, 0)');
        grad.addColorStop(0.5, 'rgba(200, 169, 110, 0.35)');
        grad.addColorStop(1, 'rgba(200, 169, 110, 0)');
        
        cx.fillStyle = grad;
        cx.fillRect(x - 8, 0, 16, H_style);
        
        cx.beginPath();
        cx.moveTo(x, 0);
        cx.lineTo(x, H_style);
        cx.strokeStyle = 'rgba(255, 255, 255, 0.9)';
        cx.lineWidth = 2;
        cx.stroke();
      }}
      
      cx.restore();
      
      updateAmbientBlobs(frame.time);
      updateMarquee(frame.time);
      
      // Sync dotPulse animation in JS frame-by-frame
      const dot = document.querySelector('.dot');
      if (dot) {{
        const pulseCycle = (frame.time % 1.2) / 1.2;
        const t = Math.sin(pulseCycle * Math.PI * 2);
        const opacity = 0.7 + t * 0.3;
        const scale = 0.85 + t * 0.15;
        dot.style.opacity = opacity;
        dot.style.transform = `scale(${{scale}})`;
      }}
    }};

    function updateAmbientBlobs(time) {{
      const t1 = (time % 18) / 18 * Math.PI * 2;
      const x1 = -50 + Math.sin(t1) * 5;
      const y1 = 10 + Math.cos(t1) * 30;
      const s1 = 1.0 + Math.sin(t1) * 0.05;
      document.getElementById('amb1').style.transform = `translateX(${{x1}}%) translateY(${{y1}}px) scale(${{s1}})`;
      
      const t2 = (time % 22) / 22 * Math.PI * 2;
      const x2 = 30 + Math.sin(t2) * 30;
      const y2 = -30 - Math.cos(t2) * 30;
      const s2 = 1.05 + Math.sin(t2) * 0.05;
      document.getElementById('amb2').style.transform = `translate(${{x2}}px, ${{y2}}px) scale(${{s2}})`;
      
      const t3 = (time % 25) / 25 * Math.PI * 2;
      const x3 = -30 + Math.sin(t3) * 30;
      const y3 = -20 - Math.cos(t3) * 20;
      const s3 = 1.05 + Math.sin(t3) * 0.05;
      document.getElementById('amb3').style.transform = `translate(${{x3}}px, ${{y3}}px) scale(${{s3}})`;
    }}

    function updateMarquee(time) {{
      const titleEl = document.getElementById('npTitle');
      const inner = titleEl.querySelector('.np-title-text');
      if (!inner) return;
      const overflow = inner.scrollWidth > titleEl.clientWidth + 2;
      if (!overflow) {{
        inner.style.transform = 'none';
        return;
      }}
      const distance = inner.scrollWidth - titleEl.clientWidth + 24;
      const duration = Math.max(8, distance / 20);
      
      const t = time % duration;
      const pct = t / duration;
      let offset = 0;
      if (pct < 0.1) {{
        offset = 0;
      }} else if (pct > 0.9) {{
        offset = -distance;
      }} else {{
        const progress = (pct - 0.1) / 0.8;
        offset = -distance * progress;
      }}
      inner.style.transform = `translateX(${{offset}}px)`;
    }}

    window.onload = init;
  </script>
</body>
</html>"""
    
    with open(os.path.join(task_dir, "render.html"), "w", encoding="utf-8") as f:
        f.write(render_html_template)

def run_export(task_id, task_dir, start_t, end_t, fps, aspect, fade_in, fade_out, speed, resolution="1080p"):
    from concurrent.futures import ThreadPoolExecutor
    from playwright.sync_api import sync_playwright
    import glob
    
    try:
        # Determine width, height, and scale
        if aspect == "9:16":
            width, height = 1080, 1920
            scale = 2.22
        else:
            width, height = 1920, 1080
            scale = 1.9
            
        duration = end_t - start_t
        total_frames = int(duration * fps)
        
        tasks[task_id]["status"] = "Menganalisis audio..."
        tasks[task_id]["progress"] = 2
        
        # Local server URL
        url = f"http://127.0.0.1:{HTTP_PORT}/.export_temp/{task_id}/render.html"
        
        # Determine device scale factor for screenshot quality
        dsf = 2 if resolution == "4k" else 1
        
        num_workers = min(4, total_frames)
        if num_workers < 1:
            num_workers = 1
            
        completed_frames = 0
        progress_lock = threading.Lock()
        
        def render_worker(worker_id, frame_indices):
            nonlocal completed_frames
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=[
                        "--autoplay-policy=no-user-gesture-required",
                        "--disable-background-timer-throttling",
                        "--disable-backgrounding-occluded-windows",
                        "--disable-renderer-backgrounding"
                    ]
                )
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=dsf
                )
                page = context.new_page()
                page.goto(url)
                
                # Wait for render ready
                page.wait_for_function("window.renderReady === true || window.renderError !== undefined", timeout=60000)
                
                error_msg = page.evaluate("window.renderError")
                if error_msg:
                    raise RuntimeError(f"Browser rendering error: {error_msg}")
                    
                # No manual scale needed - card now fills screen natively using CSS
                pass
                
                # Settle
                time.sleep(0.5)
                
                for idx in frame_indices:
                    page.evaluate(f"window.setFrame({idx})")
                    frame_path = os.path.join(task_dir, f"frame_{idx:05d}.jpg")
                    page.screenshot(path=frame_path, type="jpeg", quality=80)
                    
                    with progress_lock:
                        completed_frames += 1
                        tasks[task_id]["progress"] = 5 + int(completed_frames / total_frames * 80)
                        
                context.close()
                browser.close()
                
        # Distribute frames
        worker_frames = [[] for _ in range(num_workers)]
        for i in range(total_frames):
            worker_frames[i % num_workers].append(i)
            
        tasks[task_id]["status"] = "Mengekstrak frame..."
        
        # Run parallel threads
        with ThreadPoolExecutor(max_workers=num_workers) as executor:
            futures = [
                executor.submit(render_worker, w, worker_frames[w])
                for w in range(num_workers)
            ]
            # Wait for all threads to finish and raise any errors
            for future in futures:
                future.result()
                
        tasks[task_id]["status"] = "Memproses audio & video..."
        tasks[task_id]["progress"] = 88
        
        # Process audio using ffmpeg
        audio_in = os.path.join(task_dir, "audio.mp3")
        audio_out = os.path.join(task_dir, "audio_processed.mp3")
        
        # Cut audio and apply fade filters
        audio_filter = f"afade=t=in:ss=0:d={fade_in},afade=t=out:st={duration - fade_out}:d={fade_out}"
        if abs(speed - 1.0) > 0.01:
            audio_filter += f",atempo={speed}"
            duration = duration / speed
            
        audio_cmd = [
            "ffmpeg", "-y",
            "-ss", str(start_t),
            "-to", str(end_t),
            "-i", audio_in,
            "-af", audio_filter,
            audio_out
        ]
        subprocess.run(audio_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        
        tasks[task_id]["progress"] = 92
        tasks[task_id]["status"] = "Menyusun video MP4..."
        
        # Compile frames and audio using FFmpeg into MP4 (H264/AAC)
        video_out = os.path.join(task_dir, "output.mp4")
        
        # Compile command from JPEG frames
        compile_cmd = [
            "ffmpeg", "-y",
            "-framerate", str(fps),
            "-i", os.path.join(task_dir, "frame_%05d.jpg"),
            "-i", audio_out,
        ]
        
        # Set video filters for scaling if 720p or 480p is selected
        ffmpeg_filters = []
        if resolution == "720p":
            if aspect == "9:16":
                ffmpeg_filters.append("scale=720:1280")
            else:
                ffmpeg_filters.append("scale=1280:720")
        elif resolution == "480p":
            if aspect == "9:16":
                ffmpeg_filters.append("scale=480:854")
            else:
                ffmpeg_filters.append("scale=854:480")
                
        if ffmpeg_filters:
            compile_cmd.extend(["-vf", ",".join(ffmpeg_filters)])
            
        compile_cmd.extend([
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-crf", "18",
            "-preset", "veryfast",
            "-c:a", "aac",
            "-shortest",
            video_out
        ])
        
        subprocess.run(compile_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        
        # Cleanup temporary files
        for f in glob.glob(os.path.join(task_dir, "frame_*.jpg")):
            try:
                os.remove(f)
            except Exception:
                pass
                
        tasks[task_id]["progress"] = 100
        tasks[task_id]["status"] = "Selesai"
        tasks[task_id]["done"] = True
        
        print(f"Export successfully completed for task {task_id}")
        
    except Exception as e:
        print(f"Export failed for task {task_id}. Error: {e}")
        tasks[task_id]["error"] = str(e)
        tasks[task_id]["done"] = True
if __name__ == '__main__':
    print("Sqezee Noso Music Player Export Server running on http://localhost:5000")
    app.run(host='127.0.0.1', port=5000)
