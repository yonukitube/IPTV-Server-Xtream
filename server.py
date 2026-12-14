from flask import Flask, Response, jsonify, request, render_template_string, redirect

import os
import socket
import subprocess
import threading
import time
import queue
import json
import uuid
import re
import tempfile
import urllib.request
import urllib.error


app = Flask(__name__)


# =========================
# CONFIG
# =========================

USERNAME = "test"
PASSWORD = "1234"

VIDEO_FOLDER = "videos"
CHANNEL_IDS_FILE = "channel_ids.json"

HOST = "0.0.0.0"

PORT = 8080



# =========================
# GLOBAL DATA
# =========================

# Active stream state, keyed by persistent channel ID.
streams = {}
processes = {}  # Kept for compatibility with existing status/cleanup code.
stream_lock = threading.RLock()
channel_ids_lock = threading.RLock()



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


def get_channel_ids():
    """Return stable integer IDs for media filenames.

    IDs are persisted so adding/removing a file does not renumber other channels.
    Removed filenames keep their old IDs reserved; this avoids accidental reuse.
    """
    os.makedirs(VIDEO_FOLDER, exist_ok=True)
    with channel_ids_lock:
        try:
            with open(CHANNEL_IDS_FILE, "r", encoding="utf-8") as f:
                mapping = json.load(f)
            if not isinstance(mapping, dict):
                mapping = {}
        except (OSError, ValueError, TypeError):
            mapping = {}

        used = {int(v) for v in mapping.values() if str(v).isdigit() and int(v) > 0}
        next_id = max(used, default=0) + 1
        changed = False

        for filename in get_sources():
            value = mapping.get(filename)
            if not (isinstance(value, int) and value > 0):
                while next_id in used:
                    next_id += 1
                mapping[filename] = next_id
                used.add(next_id)
                next_id += 1
                changed = True

        if changed or not os.path.exists(CHANNEL_IDS_FILE):
            temp_path = CHANNEL_IDS_FILE + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(mapping, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, CHANNEL_IDS_FILE)

        return {name: int(cid) for name, cid in mapping.items()
                if isinstance(cid, int) and cid > 0}


def get_source_by_channel_id(channel_id):
    mapping = get_channel_ids()
    for filename, assigned_id in mapping.items():
        if assigned_id == channel_id and os.path.isfile(os.path.join(VIDEO_FOLDER, filename)):
            return filename
    return None


def get_channel_id(filename):
    return get_channel_ids().get(filename)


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

    channel_ids = get_channel_ids()
    for source in sources:
        stream_id = channel_ids[source]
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
                "max_connections": "100",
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
        channel_ids = get_channel_ids()
        result = []

        for source in sources:
            i = channel_ids[source]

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


def _broadcast_stream_data(state, data):
    """Fan out one encoded chunk to every viewer's private queue."""
    with stream_lock:
        subscribers = list(state["subscribers"])

    for subscriber in subscribers:
        try:
            subscriber.put_nowait(data)
        except queue.Full:
            # Keep playback near the live edge for a slow client only.
            try:
                subscriber.get_nowait()
            except queue.Empty:
                pass
            try:
                subscriber.put_nowait(data)
            except queue.Full:
                pass


def _finish_stream(channel, state):
    with stream_lock:
        for subscriber in list(state["subscribers"]):
            try:
                subscriber.put_nowait(None)
            except queue.Full:
                try:
                    subscriber.get_nowait()
                    subscriber.put_nowait(None)
                except (queue.Empty, queue.Full):
                    pass
        if streams.get(channel) is state:
            streams.pop(channel, None)
        if processes.get(channel) is state.get("process"):
            processes.pop(channel, None)


def _run_local_stream(channel, source_name, state):
    video = os.path.join(VIDEO_FOLDER, source_name)
    is_audio = video.lower().endswith(".mp3")

    if is_audio:
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-re",
            "-stream_loop", "-1", "-i", video,
            "-f", "lavfi", "-i", "color=c=black:s=1280x720:r=25",
            "-map", "1:v:0", "-map", "0:a:0",
            "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            "-ar", "44100", "-f", "mpegts", "-mpegts_flags", "+resend_headers", "pipe:1"
        ]
    else:
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-re",
            "-stream_loop", "-1", "-i", video,
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-ar", "44100", "-f", "mpegts", "-mpegts_flags", "+resend_headers", "pipe:1"
        ]

    process = None
    stderr_file = tempfile.TemporaryFile(mode="w+b")
    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=stderr_file,
            bufsize=0
        )
        state["process"] = process
        with stream_lock:
            if streams.get(channel) is state:
                processes[channel] = process

        print("STREAM STARTED:", channel, source_name)

        while not state["stop_event"].is_set():
            data = process.stdout.read(188 * 100)
            if not data:
                break
            _broadcast_stream_data(state, data)

        if state["stop_event"].is_set() and process.poll() is None:
            process.terminate()

        try:
            return_code = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            return_code = process.wait()

        stderr_file.seek(0)
        error_text = stderr_file.read().decode("utf-8", errors="replace").strip()
        if return_code != 0:
            print("FFMPEG EXIT:", channel, "code=", return_code)
            if error_text:
                print("FFMPEG ERROR:", channel, error_text[-4000:])
        else:
            print("FFMPEG EXIT:", channel, "code=0")

    except Exception as e:
        print("FFMPEG START/RUN ERROR:", channel, repr(e))
    finally:
        if process is not None:
            try:
                if process.stdout:
                    process.stdout.close()
            except Exception:
                pass
        stderr_file.close()
        print("STREAM STOPPED:", channel)
        _finish_stream(channel, state)


def _run_remote_stream(channel, source_name, manifest, state):
    response = None
    try:
        print("REMOTE STREAM CONNECTING:", manifest["stream_url"])
        response = fetch_remote_stream(manifest["stream_url"])
        state["process"] = response
        with stream_lock:
            if streams.get(channel) is state:
                processes[channel] = response

        print("REMOTE STREAM STARTED:", channel, source_name)
        while not state["stop_event"].is_set():
            data = response.read(188 * 100)
            if not data:
                break
            _broadcast_stream_data(state, data)
    except Exception as e:
        if not state["stop_event"].is_set():
            print("REMOTE STREAM ERROR:", channel, repr(e))
    finally:
        try:
            if response is not None:
                response.close()
        except Exception:
            pass
        print("REMOTE STREAM STOPPED:", channel)
        _finish_stream(channel, state)


def create_stream(channel):
    """Subscribe this HTTP viewer to a channel's shared encoder/relay."""
    source_name = get_source_by_channel_id(channel)
    if source_name is None:
        return None

    manifest = load_remote_manifest(source_name)
    subscriber = queue.Queue(maxsize=120)

    with stream_lock:
        state = streams.get(channel)
        if state is not None and state.get("source") == source_name and state["thread"].is_alive():
            # A viewer returned during the grace period: cancel the pending stop.
            stop_timer = state.get("stop_timer")
            if stop_timer is not None:
                stop_timer.cancel()
                state["stop_timer"] = None
            state["subscribers"].add(subscriber)
            return subscriber

        # Discard a stale state before starting a replacement worker.
        if state is not None:
            state["stop_event"].set()

        state = {
            "source": source_name,
            "subscribers": {subscriber},
            "stop_event": threading.Event(),
            "process": None,
            "thread": None,
            "stop_timer": None,
        }
        streams[channel] = state

        target = (
            _run_remote_stream
            if manifest else _run_local_stream
        )
        args = (channel, source_name, manifest, state) if manifest else (channel, source_name, state)
        thread = threading.Thread(target=target, args=args, daemon=True)
        state["thread"] = thread
        thread.start()

    return subscriber


def stop_channel_stream(channel):
    with stream_lock:
        state = streams.get(channel)
        if state is None:
            return
        stop_timer = state.get("stop_timer")
        if stop_timer is not None:
            stop_timer.cancel()
            state["stop_timer"] = None
        state["stop_event"].set()
        process = state.get("process")
        if process is not None:
            try:
                if hasattr(process, "terminate"):
                    process.terminate()
                elif hasattr(process, "close"):
                    process.close()
            except Exception:
                pass


def _stop_stream_after_grace(channel, state):
    """Stop a channel only if it still has no viewers after the grace period."""
    with stream_lock:
        # Ignore an old timer if this channel has already been replaced.
        if streams.get(channel) is not state:
            return
        state["stop_timer"] = None
        if state["subscribers"]:
            return

        state["stop_event"].set()
        process = state.get("process")
        if process is not None:
            try:
                if hasattr(process, "terminate"):
                    process.terminate()
                elif hasattr(process, "close"):
                    process.close()
            except Exception as e:
                print("STREAM STOP ERROR:", channel, repr(e))
        print("STREAM GRACE PERIOD EXPIRED:", channel)


def unsubscribe_stream(channel, subscriber):
    with stream_lock:
        state = streams.get(channel)
        if state is None:
            return

        state["subscribers"].discard(subscriber)
        if not state["subscribers"] and state.get("stop_timer") is None:
            print("STREAM IDLE - waiting 10 seconds:", channel)
            timer = threading.Timer(
                10.0,
                _stop_stream_after_grace,
                args=(channel, state)
            )
            timer.daemon = True
            state["stop_timer"] = timer
            timer.start()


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



# Xtream clients use several URL forms for the same live stream.
# Keep the original .ts endpoint and accept the two forms seen in client logs.
@app.route("/live/<user>/<password>/<int:id>.ts")
@app.route("/live/<user>/<password>/<int:id>")
@app.route("/<user>/<password>/<int:id>")
def live(user, password, id):
    if user != USERNAME or password != PASSWORD:
        return "Denied", 403

    subscriber = create_stream(id)
    if subscriber is None:
        return "Missing", 404

    try:
        first_data = subscriber.get(timeout=20)
    except queue.Empty:
        unsubscribe_stream(id, subscriber)
        return "Stream failed to start", 503

    if first_data is None:
        unsubscribe_stream(id, subscriber)
        return "Stream ended", 503

    def gen():
        try:
            yield first_data
            while True:
                try:
                    data = subscriber.get(timeout=20)
                except queue.Empty:
                    with stream_lock:
                        state = streams.get(id)
                        worker_alive = state is not None and state["thread"].is_alive()
                    if not worker_alive:
                        break
                    continue

                if data is None:
                    break
                yield data
        finally:
            unsubscribe_stream(id, subscriber)

    return Response(
        gen(),
        mimetype="video/mp2t",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
            "Connection": "keep-alive"
        }
    )


@app.route("/xmltv.php")
def xmltv():
    """Return a valid empty XMLTV document for clients that request EPG."""
    user = request.args.get("username", "")
    password = request.args.get("password", "")
    if user != USERNAME or password != PASSWORD:
        return "Unauthorized", 401

    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<tv></tv>\n'
    return Response(
        xml,
        content_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
    )


@app.route("/server_status")
def server_status():
    if request.args.get("username") != USERNAME or request.args.get("password") != PASSWORD:
        return jsonify({"status": "unauthorized"}), 401

    mapping = get_channel_ids()
    with stream_lock:
        active = []
        total_viewers = 0
        for channel, state in streams.items():
            viewers = len(state["subscribers"])
            total_viewers += viewers
            active.append({
                "channel_id": channel,
                "source": state["source"],
                "viewers": viewers,
                "worker_alive": state["thread"].is_alive()
            })

    return jsonify({
        "total_channels": len(get_sources()),
        "active_channels": len(active),
        "total_viewers": total_viewers,
        "channels": active,
        "channel_ids": mapping
    })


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


    safe_filename = os.path.basename(file.filename.replace("\\", "/"))
    if not safe_filename or safe_filename in (".", ".."):
        return jsonify({"status": "error", "message": "Invalid filename"}), 400

    save_path = os.path.join(VIDEO_FOLDER, safe_filename)



    try:

        file.save(save_path)



        # مسح الكاش القديم إذا موجود

        if "clear_hls" in globals():

            clear_hls()



        return jsonify({

            "status": "success",

            "message": "File uploaded",

            "filename": safe_filename

        })



    except Exception as e:


        return jsonify({

            "status": "error",

            "message": str(e)

        }), 500








@app.route("/delete/<name>")
def delete(name):
    safe_name = os.path.basename(name)
    file_path = os.path.join(VIDEO_FOLDER, safe_name)

    if os.path.isfile(file_path):
        channel_id = get_channel_id(safe_name)
        if channel_id is not None:
            stop_channel_stream(channel_id)
        os.remove(file_path)

    if "clear_hls" in globals():
        try:
            clear_hls()
        except Exception as e:
            print("HLS CLEANUP ERROR:", e)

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
