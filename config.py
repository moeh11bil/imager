import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB

    ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

    UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
    OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")

    # Model AI untuk hapus background (rembg). Kualitas terbaik = "birefnet-general"
    # (973 MB, lambat di CPU); kualitas & kecepatan seimbang =
    # "isnet-general-use" (~6 dtk); paling cepat = "u2net" (~2,5 dtk).
    REMBG_MODEL = os.environ.get("REMBG_MODEL", "isnet-general-use")

    # Perbaiki tepi (halo putih) saat menghapus background.
    # Alpha matting memperhalus rambut & menghilangkan pinggiran blur.
    REMBG_ALPHA_MATTING = os.environ.get("REMBG_ALPHA_MATTING", "1") == "1"
    REMBG_MATTING_FG_THRESHOLD = int(os.environ.get("REMBG_MATTING_FG", "240"))
    REMBG_MATTING_BG_THRESHOLD = int(os.environ.get("REMBG_MATTING_BG", "10"))
    REMBG_MATTING_ERODE_SIZE = int(os.environ.get("REMBG_MATTING_ERODE", "4"))
    # Defringe: hilangkan sisa warna tepi berdasarkan rata-rata warna background.
    REMBG_DEFRINGE = os.environ.get("REMBG_DEFRINGE", "1") == "1"
    # Jika porsi area subjek yang berwarna putih >= nilai ini, alpha matting
    # dilewati agar tepi baju putih tidak berantakan. 0 = selalu matting.
    REMBG_WHITE_SUBJECT_RATIO = float(os.environ.get("REMBG_WHITE_SUBJECT_RATIO", "0.25"))
    # Rapikan tepi mask pada jalur non-matting (baju putih dkk.):
    #   REFINE_BLUR  = radius blur alpha (0 = otomatis 2-5px sesuai ukuran),
    #   REFINE_TRIM  = alpha di bawah ini dihapus (anti-debu/halo),
    #   REFINE_ERODE = erosi tambahan sesudahnya (umumnya 0).
    REMBG_REFINE = os.environ.get("REMBG_REFINE", "1") == "1"
    REMBG_REFINE_ERODE = int(os.environ.get("REMBG_REFINE_ERODE", "0"))
    REMBG_REFINE_BLUR = float(os.environ.get("REMBG_REFINE_BLUR", "0"))
    REMBG_REFINE_TRIM = int(os.environ.get("REMBG_REFINE_TRIM", "22"))
    REMBG_REFINE_DESPECKLE = os.environ.get("REMBG_REFINE_DESPECKLE", "1") == "1"
    # Buang 'lantai/permukaan' netral-terang di bawah subjek yang masih opak
    # (artifact model) supaya hasil tidak terkesan masih ada background bawaan.
    REMBG_FLOOR_TRIM = os.environ.get("REMBG_FLOOR_TRIM", "1") == "1"

    # File sementara dihapus jika lebih tua dari TTL (detik)
    TTL_SECONDS = 60 * 60  # 1 jam

    DEFAULT_BG_COLORS = [
        "#FFFFFF", "#F4F4F5", "#E4E4E7", "#D4D4D8",
        "#A1A1AA", "#3F3F46", "#18181B",
        "#2563EB", "#0EA5E9", "#10B981",
        "#F59E0B", "#EF4444", "#EC4899", "#8B5CF6",
    ]
