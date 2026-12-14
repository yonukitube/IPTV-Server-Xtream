from flask import Flask, Response, jsonify, request

import os
import socket
import subprocess
import threading
import time
import queue
import json
import uuid
import urllib.request
import urllib.error


app = Flask(__name__)


# =========================
# CONFIG
# =========================

USERNAME = "test"
PASSWORD = "1234"

VIDEO_FOLDER = "videos"

HOST = "0.0.0.0"

PORT = 8080



# =========================
# GLOBAL DATA
# =========================

streams = {}

processes = {}



# =========================
# GET LOCAL IP
# =========================

def get_ip():

    s = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM
    )

    try:

        s.connect(
            ("8.8.8.8", 80)
        )

        return s.getsockname()[0]


    except:

        return "127.0.0.1"


    finally:

        s.close()



# =========================
# GET VIDEOS
# =========================

def get_sources():
    """Return local media files and .ytv remote-screen manifests."""
    os.makedirs(VIDEO_FOLDER, exist_ok=True)
    return sorted(
        f for f in os.listdir(VIDEO_FOLDER)
        if f.lower().endswith((".mp4", ".mkv", ".avi", ".mp3", ".ytv"))
    )


def get_videos():
    return get_sources()


def load_remote_manifest(name):
    if not name.lower().endswith(".ytv"):
        return None

    path = os.path.join(VIDEO_FOLDER, name)

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if data.get("type") != "yonuk_remote_screen":
            return None

        url = data.get("stream_url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return None

        return data

    except Exception as e:
        print("REMOTE MANIFEST ERROR:", name, e)
        return None


def fetch_remote_stream(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Yonuk-IPTV-Server/1.0"}
    )
    return urllib.request.urlopen(req, timeout=15)



# =========================
# M3U PLAYLIST (Xtream)
# =========================

@app.route("/get.php", methods=["GET"])
def get_m3u():
    user = request.args.get("username", "")
    password = request.args.get("password", "")

    if user != USERNAME or password != PASSWORD:
        return "Unauthorized", 401

    # Use the same ordered source list and IDs as get_live_streams().
    sources = get_sources()
    base_url = request.host_url.rstrip("/")
    lines = ["#EXTM3U"]

    from urllib.parse import quote

    for stream_id, source in enumerate(sources, 1):
        manifest = load_remote_manifest(source)
        name = (
            manifest.get("name", os.path.splitext(source)[0])
            if manifest else os.path.splitext(source)[0]
        )
        # Keep each EXTINF entry on one line and safely quote its display name.
        name = str(name).replace("\r", " ").replace("\n", " ").replace('"', "'")
        stream_url = (
            f"{base_url}/live/"
            f"{quote(USERNAME, safe='')}/"
            f"{quote(PASSWORD, safe='')}/"
            f"{stream_id}.ts"
        )
        lines.append(
            f'#EXTINF:-1 tvg-name="{name}" group-title="Videos",{name}'
        )
        lines.append(stream_url)

    return Response(
        "\n".join(lines) + "\n",
        mimetype="audio/x-mpegurl",
        headers={
            "Content-Disposition": 'inline; filename="playlist.m3u"',
            "Cache-Control": "no-cache, no-store, must-revalidate"
        }
    )


# =====================
# XTREAM API
# =====================

@app.route("/player_api.php")
def player_api():

    user = request.args.get("username")
    password = request.args.get("password")
    action = request.args.get("action")


    if user != USERNAME or password != PASSWORD:

        return jsonify({

            "user_info": {

                "auth": 0

            }

        })



    # Login information
    if action is None:

        return jsonify({

            "user_info": {

                "username": USERNAME,
                "password": PASSWORD,
                "auth": 1,
                "status": "Active",
                "exp_date": "1893456000",
                "is_trial": "0",
                "active_cons": "0",
                "created_at": "1893456000",
                "max_connections": "1",
                "allowed_output_formats": [
                    "ts"
                ]

            },


            "server_info": {

                "url": get_ip(),
                "port": "8080",
                "server_protocol": "http",
                "https_port": "",
                "rtmp_port": "",
                "timezone": "UTC"

            }

        })




    # Categories
    if action == "get_live_categories":

        return jsonify([

            {

                "category_id": "1",
                "category_name": "Videos",
                "parent_id": 0

            }

        ])





    # Videos list
    if action == "get_live_streams":

        sources = get_sources()
        result = []

        for i, source in enumerate(sources, 1):

            manifest = load_remote_manifest(source)

            result.append({
                "num": i,
                "name": (
                    manifest.get("name", os.path.splitext(source)[0])
                    if manifest else os.path.splitext(source)[0]
                ),
                "stream_type": "live",
                "stream_id": i,
                "category_id": "1",
                "container_extension": "ts",
                "stream_icon": "",
                "tv_archive": 0,
                "tv_archive_duration": 0,
                "added": str(int(time.time())),
                "direct_source":
                    f"http://{get_ip()}:8080/live/{USERNAME}/{PASSWORD}/{i}.ts"
            })

        return jsonify(result)




    return jsonify([])






# =====================
# Stream
# =====================


def create_stream(channel):

    sources = get_sources()

    if channel < 1 or channel > len(sources):
        return None

    source_name = sources[channel - 1]
    manifest = load_remote_manifest(source_name)

    # Remote screen: relay the phone's MPEG-TS stream.
    if manifest:
        if channel in processes and channel in streams:
            return streams[channel]

        q = queue.Queue(maxsize=1800)

        def run_remote():
            response = None

            try:
                print("REMOTE STREAM CONNECTING:", manifest["stream_url"])

                response = fetch_remote_stream(
                    manifest["stream_url"]
                )

                processes[channel] = response

                while True:
                    data = response.read(188 * 100)

                    if not data:
                        break

                    try:
                        q.put(data, timeout=2)
                    except queue.Full:
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            q.put_nowait(data)
                        except queue.Full:
                            pass

            except Exception as e:
                print("REMOTE STREAM ERROR:", e)

            finally:
                try:
                    if response is not None:
                        response.close()
                except Exception:
                    pass

                if processes.get(channel) is response:
                    processes.pop(channel, None)

                print("REMOTE STREAM STOPPED:", channel)

        streams[channel] = q

        threading.Thread(
            target=run_remote,
            daemon=True
        ).start()

        return q

    # Existing local-file behavior.
    video = os.path.join(VIDEO_FOLDER, source_name)

    if channel in processes:

        process = processes[channel]

        if process.poll() is None and channel in streams:
            return streams[channel]

        processes.pop(channel, None)
        streams.pop(channel, None)

    q = queue.Queue(maxsize=1800)

    def run_ffmpeg():

        is_audio = video.lower().endswith(".mp3")

        if is_audio:

            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel", "error",
                "-re",
                "-stream_loop", "-1",
                "-i", video,
                "-f", "lavfi",
                "-i", "color=c=black:s=1280x720:r=25",
                "-map", "1:v:0",
                "-map", "0:a:0",
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "128k",
                "-ar", "44100",
                "-f", "mpegts",
                "-mpegts_flags", "+resend_headers",
                "pipe:1"
            ]

        else:

            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel", "error",
                "-re",
                "-stream_loop", "-1",
                "-i", video,
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "128k",
                "-ar", "44100",
                "-f", "mpegts",
                "-mpegts_flags", "+resend_headers",
                "pipe:1"
            ]

        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0
            )
        except Exception as e:
            print("FFMPEG START ERROR:", e)
            return

        processes[channel] = process

        print("STREAM STARTED:", channel, source_name)

        try:
            while True:

                data = process.stdout.read(188 * 100)

                if not data:
                    break

                try:
                    q.put(data, timeout=2)

                except queue.Full:

                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass

                    try:
                        q.put_nowait(data)
                    except queue.Full:
                        pass

        finally:

            if processes.get(channel) is process:
                processes.pop(channel, None)

            print("STREAM STOPPED:", channel)

    streams[channel] = q

    threading.Thread(
        target=run_ffmpeg,
        daemon=True
    ).start()

    return q


@app.route("/remote-screen/register", methods=["POST"])
def register_remote_screen():

    payload = request.get_json(silent=True) or {}

    name = str(payload.get("name") or "Phone Screen").strip()[:80]
    stream_url = str(payload.get("stream_url") or "").strip()

    if not stream_url.startswith(("http://", "https://")):
        return jsonify({
            "status": "error",
            "message": "stream_url must start with http:// or https://"
        }), 400

    stream_id = uuid.uuid4().hex[:12]

    return jsonify({
        "status": "success",
        "stream_id": stream_id,
        "name": name,
        "stream_url": stream_url,
        "manifest_type": "yonuk_remote_screen",
        "version": 1
    })


@app.route("/remote-screen/manifest", methods=["POST"])
def create_remote_manifest():

    payload = request.get_json(silent=True) or {}

    name = str(payload.get("name") or "Phone Screen").strip()[:80]
    stream_url = str(payload.get("stream_url") or "").strip()

    if not stream_url.startswith(("http://", "https://")):
        return jsonify({
            "status": "error",
            "message": "stream_url must start with http:// or https://"
        }), 400

    safe = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip() or "Phone Screen"
    filename = safe + ".ytv"
    n = 2

    while os.path.exists(os.path.join(VIDEO_FOLDER, filename)):
        filename = f"{safe} ({n}).ytv"
        n += 1

    manifest = {
        "type": "yonuk_remote_screen",
        "version": 1,
        "name": name,
        "stream_url": stream_url,
        "video": "h264",
        "audio": "aac",
        "container": "mpegts"
    }

    os.makedirs(VIDEO_FOLDER, exist_ok=True)

    with open(
        os.path.join(VIDEO_FOLDER, filename),
        "w",
        encoding="utf-8"
    ) as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    return jsonify({
        "status": "success",
        "filename": filename,
        "manifest": manifest
    })



@app.route("/live/<user>/<password>/<int:id>.ts")
def live(user, password, id):

    if user != USERNAME or password != PASSWORD:
        return "Denied", 403


    q = create_stream(id)


    if q is None:
        return "Missing", 404


    # =========================
    # انتظار أول بيانات حقيقية
    # =========================

    try:

        first_data = q.get(
            timeout=15
        )

    except queue.Empty:

        return "Stream failed to start", 503


    def gen():

        # إرسال أول جزء حصلنا عليه
        if first_data:
            yield first_data


        while True:

            try:

                data = q.get(
                    timeout=15
                )

                if data:
                    yield data


            except queue.Empty:

                # إذا لم يعد FFmpeg يعمل
                # ننهي الاتصال بدل تحميل أبدي

                process = processes.get(id)

                if process is None:
                    break

                if hasattr(process, "poll"):
                    if process.poll() is not None:
                        break


    return Response(

        gen(),

        mimetype="video/mp2t",

        headers={

            "Cache-Control":
            "no-cache, no-store, must-revalidate",

            "Pragma":
            "no-cache",

            "Expires":
            "0",

            "Connection":
            "keep-alive"

        }

    )


# =====================
# PANEL
# =====================


@app.route("/",methods=["GET"])
def panel():

    html="""

<html>

<head>

<title>IPTV Panel</title>

<meta name="viewport" content="width=device-width">

</head>


<body>


<h2>IPTV Control Panel</h2>


<h3>videos Video</h3>


<form method="post" action="/upload" enctype="multipart/form-data">

<input type="file" name="file">


<button>

Upload

</button>

</form>



<hr>


<h3>Update</h3>


{% for v in videos %}


<p>

{{v}}


<a href="/delete/{{v}}">

<button>

Delete

</button>

</a>


</p>


{% endfor %}



</body>

</html>

"""


    return render_template_string(

        html,

        videos=get_videos()

    )







@app.route("/upload", methods=["POST"])
def upload():

    if "file" not in request.files:

        return jsonify({

            "status": "error",

            "message": "No file"

        }), 400



    file = request.files["file"]


    if file.filename == "":

        return jsonify({

            "status": "error",

            "message": "No filename"

        }), 400



    # السماح بالفيديو والصوت

    allowed = (

        ".mp4",
        ".mkv",
        ".avi",
        ".mp3"

    )


    if not file.filename.lower().endswith(allowed):

        return jsonify({

            "status": "error",

            "message": "File type not supported"

        }), 400



    # حفظ داخل مجلد IPTV

    os.makedirs(

        VIDEO_FOLDER,

        exist_ok=True

    )


    save_path = os.path.join(

        VIDEO_FOLDER,

        file.filename

    )



    try:

        file.save(save_path)



        # مسح الكاش القديم إذا موجود

        if "clear_hls" in globals():

            clear_hls()



        # إيقاف القنوات القديمة

        if "streams" in globals():

            streams.clear()



        if "processes" in globals():

            for channel, process in list(processes.items()):

                try:

                    process.terminate()

                except:

                    pass


            processes.clear()



        return jsonify({

            "status": "success",

            "message": "File uploaded",

            "filename": file.filename

        })



    except Exception as e:


        return jsonify({

            "status": "error",

            "message": str(e)

        }), 500








@app.route("/delete/<name>")
def delete(name):

    import os


    # File path
    file_path = os.path.join(
        VIDEO_FOLDER,
        name
    )


    # Delete video or audio file

    if os.path.exists(file_path):

        os.remove(file_path)



    # Clear HLS cache

    clear_hls()



    return redirect("/")






# =====================
# START
# =====================


def run_iptv():

    app.run(

        host="0.0.0.0",

        port=8080,

        threaded=True

    )





if __name__ == "__main__":

    import subprocess
    import socket


    def get_ip():
        s = socket.socket(
            socket.AF_INET,
            socket.SOCK_DGRAM
        )

        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]

        finally:
            s.close()



    os.makedirs(
        VIDEO_FOLDER,
        exist_ok=True
    )

    os.makedirs(
        "hls",
        exist_ok=True
    )


    ip = get_ip()


    print("======================")
    print("      IPTV SERVER")
    print("======================")

    print(
        "IPTV:"
        f" http://{ip}:8080"
    )

    print(
        "CONTROL PANEL:"
        f" http://{ip}:5000"
    )

    print("======================")


    # تشغيل لوحة التحكم تلقائياً
    subprocess.Popen(
        [
            "python",
            "panel.py"
        ]
    )


    # تشغيل IPTV
    app.run(
        host="0.0.0.0",
        port=8080,
        threaded=True
    )
