import os
import wave
import struct
import json
import requests
import time
from PIL import Image, ImageDraw

def create_test_assets():
    # 1. Create a 3-second silent WAV file
    wav_path = "test.wav"
    with wave.open(wav_path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(44100)
        # 3 seconds of silence
        for _ in range(44100 * 3):
            f.writeframesraw(struct.pack("<h", 0))
    print(f"Created silent audio: {wav_path}")

    # 2. Create a dummy JPEG image
    img_path = "cover.jpg"
    img = Image.new("RGB", (200, 200), color=(200, 169, 110))
    d = ImageDraw.Draw(img)
    d.text((50, 90), "Sqezee Noso", fill=(0, 0, 0))
    img.save(img_path)
    print(f"Created dummy cover: {img_path}")
    
    return wav_path, img_path

def test_export_server(wav_path, img_path):
    print("Sending export request to http://127.0.0.1:5000/export...")
    url = "http://127.0.0.1:5000/export"
    
    files = {
        'audio': ('test.wav', open(wav_path, 'rb'), 'audio/wav'),
        'cover': ('cover.jpg', open(img_path, 'rb'), 'image/jpeg')
    }
    
    data = {
        'title': 'Lagu Uji Coba',
        'artist': 'Antigravity AI',
        'startT': '0',
        'endT': '3',
        'aspect': '16:9',
        'resolution': '720p',
        'fps': '30',
        'fadeIn': '1',
        'fadeOut': '1',
        'speed': '1.0'
    }
    
    res = requests.post(url, files=files, data=data)
    if res.status_code != 200:
        print(f"Request failed with status code {res.status_code}: {res.text}")
        return
        
    task_id = res.json().get("task_id")
    print(f"Task successfully created with ID: {task_id}")
    
    # Poll status
    status_url = f"http://127.0.0.1:5000/status/{task_id}"
    while True:
        status_res = requests.get(status_url)
        if status_res.status_code != 200:
            print(f"Status check failed: {status_res.text}")
            break
            
        data = status_res.json()
        print(f"Status: {data['status']} - Progress: {data['progress']}%")
        
        if data['done']:
            if data['error']:
                print(f"Export failed with error: {data['error']}")
            else:
                print("Export completed successfully!")
                # Download file to verify
                download_url = f"http://127.0.0.1:5000/download/{task_id}"
                print(f"Downloading final video from {download_url}...")
                dl_res = requests.get(download_url)
                if dl_res.status_code == 200:
                    with open("test_output.mp4", "wb") as f:
                        f.write(dl_res.content)
                    print("Video saved as test_output.mp4!")
                else:
                    print(f"Download failed: {dl_res.text}")
            break
            
        time.sleep(1)

if __name__ == "__main__":
    wav, img = create_test_assets()
    try:
        test_export_server(wav, img)
    finally:
        # Cleanup local test inputs
        if os.path.exists(wav): os.remove(wav)
        if os.path.exists(img): os.remove(img)
