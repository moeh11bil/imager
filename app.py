import os
import time
import uuid

from flask import (
    Flask, jsonify, render_template, request, send_from_directory, url_for
)
from werkzeug.utils import secure_filename

from config import Config
from core.cleanup import cleanup_old_files


def create_app(config=Config):
    app = Flask(__name__)
    app.config.from_object(config)

    app.config.setdefault("UPLOAD_DIR", Config.UPLOAD_DIR)
    app.config.setdefault("OUTPUT_DIR", Config.OUTPUT_DIR)
    app.config.setdefault("REMBG_MODEL", Config.REMBG_MODEL)
    app.config.setdefault("REMBG_ALPHA_MATTING", Config.REMBG_ALPHA_MATTING)
    app.config.setdefault("REMBG_MATTING_FG_THRESHOLD", Config.REMBG_MATTING_FG_THRESHOLD)
    app.config.setdefault("REMBG_MATTING_BG_THRESHOLD", Config.REMBG_MATTING_BG_THRESHOLD)
    app.config.setdefault("REMBG_MATTING_ERODE_SIZE", Config.REMBG_MATTING_ERODE_SIZE)
    app.config.setdefault("REMBG_DEFRINGE", Config.REMBG_DEFRINGE)
    app.config.setdefault("REMBG_WHITE_SUBJECT_RATIO", Config.REMBG_WHITE_SUBJECT_RATIO)
    app.config.setdefault("REMBG_REFINE", Config.REMBG_REFINE)
    app.config.setdefault("REMBG_REFINE_ERODE", Config.REMBG_REFINE_ERODE)
    app.config.setdefault("REMBG_REFINE_BLUR", Config.REMBG_REFINE_BLUR)
    app.config.setdefault("REMBG_REFINE_TRIM", Config.REMBG_REFINE_TRIM)
    app.config.setdefault("REMBG_REFINE_DESPECKLE", Config.REMBG_REFINE_DESPECKLE)
    app.config.setdefault("REMBG_FLOOR_TRIM", Config.REMBG_FLOOR_TRIM)
    app.config.setdefault("TTL_SECONDS", Config.TTL_SECONDS)
    app.config.setdefault("DEFAULT_BG_COLORS", Config.DEFAULT_BG_COLORS)
    app.config.setdefault("ALLOWED_EXTENSIONS", Config.ALLOWED_EXTENSIONS)
    app.config.setdefault("MAX_CONTENT_LENGTH", Config.MAX_CONTENT_LENGTH)

    for key in ("UPLOAD_DIR", "OUTPUT_DIR"):
        os.makedirs(app.config[key], exist_ok=True)

    last_cleanup = {"ts": 0.0}

    @app.before_request
    def _cleanup():
        now = time.time()
        if now - last_cleanup["ts"] < 60:
            return
        last_cleanup["ts"] = now
        cleanup_old_files(app.config["UPLOAD_DIR"], app.config["TTL_SECONDS"])
        cleanup_old_files(app.config["OUTPUT_DIR"], app.config["TTL_SECONDS"])

    def _allowed(filename):
        return (
            "." in filename
            and filename.rsplit(".", 1)[1].lower()
            in app.config["ALLOWED_EXTENSIONS"]
        )

    def _safe_path(directory, filename):
        """Gabungkan filename ke directory dengan aman (tolak path traversal)."""
        if not filename:
            return None
        clean = secure_filename(filename)
        if not clean or clean != filename:
            return None
        base = os.path.abspath(directory)
        path = os.path.abspath(os.path.join(base, clean))
        if os.path.commonpath([path, base]) != base:
            return None
        return path

    def _save_upload(file_storage):
        if not file_storage or file_storage.filename == "":
            return None, ({"error": "Tidak ada file yang diunggah."}, 400)
        if not _allowed(file_storage.filename):
            return None, (
                {"error": "Format tidak didukung. Gunakan JPG, PNG, atau WEBP."},
                400,
            )
        ext = file_storage.filename.rsplit(".", 1)[1].lower()
        filename = f"orig_{uuid.uuid4().hex}.{ext}"
        path = os.path.join(app.config["UPLOAD_DIR"], filename)
        file_storage.save(path)
        return path, None

    def save_output(file_bytes, ext="png"):
        filename = f"result_{uuid.uuid4().hex}.{ext}"
        path = os.path.join(app.config["OUTPUT_DIR"], filename)
        with open(path, "wb") as fh:
            fh.write(file_bytes)
        return filename

    def media_url(folder, filename):
        return url_for("media", folder=folder, filename=filename)

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            bg_colors=app.config["DEFAULT_BG_COLORS"],
        )

    @app.post("/upload")
    def upload():
        path, error = _save_upload(request.files.get("image"))
        if error:
            return jsonify(error[0]), error[1]
        return jsonify({
            "success": True,
            "original": media_url("uploads", os.path.basename(path)),
            "filename": os.path.basename(path),
        })

    @app.post("/remove")
    def remove():
        from core.remover import remove_background

        filename = request.form.get("filename", "")
        path = _safe_path(app.config["UPLOAD_DIR"], filename)
        if not path or not os.path.isfile(path):
            return jsonify({"error": "File tidak ditemukan."}), 404

        try:
            with open(path, "rb") as fh:
                file_bytes = fh.read()
            report = {}
            result_bytes = remove_background(
                file_bytes,
                model_name=app.config["REMBG_MODEL"],
                alpha_matting=app.config["REMBG_ALPHA_MATTING"],
                matting_fg_threshold=app.config["REMBG_MATTING_FG_THRESHOLD"],
                matting_bg_threshold=app.config["REMBG_MATTING_BG_THRESHOLD"],
                matting_erode_size=app.config["REMBG_MATTING_ERODE_SIZE"],
                defringe=app.config["REMBG_DEFRINGE"],
                refine=app.config["REMBG_REFINE"],
                refine_erode=app.config["REMBG_REFINE_ERODE"],
                refine_blur=app.config["REMBG_REFINE_BLUR"],
                refine_trim=app.config["REMBG_REFINE_TRIM"],
                refine_despeckle=app.config["REMBG_REFINE_DESPECKLE"],
                floor_trim=app.config["REMBG_FLOOR_TRIM"],
                white_subject_ratio=app.config["REMBG_WHITE_SUBJECT_RATIO"],
                report=report,
            )
        except Exception:
            app.logger.exception("remove background failed")
            return jsonify({"error": "Gagal memproses gambar. Coba gambar lain."}), 500

        output_name = save_output(result_bytes, "png")
        return jsonify({
            "success": True,
            "result": media_url("outputs", output_name),
            "download": url_for("download", filename=output_name),
            "cutout": output_name,
            "process": report,
        })

    @app.post("/apply-background")
    def apply_background():
        from core.compositor import apply_background as apply_bg

        filename = request.form.get("filename", "")
        path = _safe_path(app.config["OUTPUT_DIR"], filename)
        if not path or not os.path.isfile(path):
            return jsonify({"error": "File tidak ditemukan."}), 404

        mode = request.form.get("mode", "transparent")
        color = request.form.get("color", "#FFFFFF")
        bg_file = request.files.get("background")

        bg_path = None
        if mode == "image" and bg_file:
            bg_path, error = _save_upload(bg_file)
            if error:
                return jsonify(error[0]), error[1]

        try:
            with open(path, "rb") as fh:
                cutout_bytes = fh.read()
            result_bytes = apply_bg(cutout_bytes, mode=mode, color=color,
                                    bg_path=bg_path)
        except ValueError as exc:
            app.logger.warning("apply background: %s", exc)
            return jsonify({"error": "Warna atau gambar background tidak valid."}), 400
        except Exception:
            app.logger.exception("apply background failed")
            return jsonify({"error": "Gagal menerapkan background. Coba lagi."}), 500

        output_name = save_output(result_bytes, "png")
        return jsonify({
            "success": True,
            "result": media_url("outputs", output_name),
            "download": url_for("download", filename=output_name),
        })

    @app.get("/media/<folder>/<path:filename>")
    def media(folder, filename):
        if folder not in ("uploads", "outputs"):
            return jsonify({"error": "Folder tidak valid."}), 400
        folder_dir = app.config["UPLOAD_DIR" if folder == "uploads" else "OUTPUT_DIR"]
        return send_from_directory(folder_dir, filename)

    @app.get("/download/<path:filename>")
    def download(filename):
        return send_from_directory(
            app.config["OUTPUT_DIR"], filename, as_attachment=True
        )

    return app


if __name__ == "__main__":
    create_app().run(debug=True, port=5000)