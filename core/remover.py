import io

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from rembg import remove, new_session
from pymatting.foreground.estimate_foreground_ml import estimate_foreground_ml
from scipy import ndimage

_sessions = {}


def _get_session(model_name):
    session = _sessions.get(model_name)
    if session is None:
        session = new_session(model_name)
        _sessions[model_name] = session
    return session


def remove_background(
    file_bytes,
    model_name="isnet-general-use",
    alpha_matting=True,
    matting_fg_threshold=240,
    matting_bg_threshold=10,
    matting_erode_size=4,
    defringe=True,
    refine=True,
    refine_erode=0,
    refine_blur=0,
    refine_trim=22,
    refine_despeckle=True,
    floor_trim=True,
    white_subject_ratio=0.30,
    report=None,
):
    input_image = Image.open(io.BytesIO(file_bytes))
    original = _coerce_rgb(ImageOps.exif_transpose(input_image))

    session = _get_session(model_name)
    base_kwargs = {
        "session": session,
        "only_mask": False,
        "alpha_matting": False,
        "alpha_matting_morphology": 0,
    }

    # Pass 1 (tanpa matting): hasil + mask dasar
    base = remove(original.convert("RGB"), **base_kwargs).convert("RGBA")

    # Alpha matting merusak tepi subjek yang didominasi putih + background terang
    # (mis. baju putih di depan sky/dinding). Jika kasus ini terdeteksi,
    # lewati matting; warna tepi tetap dibersihkan _decontaminate.
    white_ratio = _white_body_ratio(base)
    bg_lightness = _bg_lightness(base, original)
    bg_std = _bg_flatness(base, original)
    skip_matting = _skip_matting(
        white_ratio, bg_lightness, bg_std, ratio=white_subject_ratio
    )
    use_matting = bool(alpha_matting and not skip_matting)
    if report is not None:
        report["white_body_ratio"] = white_ratio
        report["background_lightness"] = bg_lightness
        report["mode"] = "matting" if use_matting else "defringe"
    cutout = base
    if use_matting:
        mat_kwargs = {
            **base_kwargs,
            "alpha_matting": True,
            "alpha_matting_foreground_threshold": matting_fg_threshold,
            "alpha_matting_background_threshold": matting_bg_threshold,
            "alpha_matting_erode_size": matting_erode_size,
        }
        try:
            cutout = remove(original.convert("RGB"), **mat_kwargs).convert("RGBA")
        except Exception:
            cutout = base  # gagal -> hasil pass 1
    elif refine:
        cutout = _refine_edges(
            cutout,
            original=original,
            erode_px=refine_erode,
            blur_r=refine_blur,
            trim=refine_trim,
            despeckle=refine_despeckle,
        )

    if floor_trim:
        cutout = _floor_trim(cutout, original)

    # Sisa warna background di tepi siluet (jalan pada jalur defringe/biasa;
    # mode matting dilewati -- alpha-nya lembut, fringe keras tak relevan).
    if not use_matting:
        cutout = _kill_bg_fringe(cutout, original)
        # Sisa dinding di mahkota/sela rambut: jangkauan dari transparan
        # (near=7) tak sampai, jadi dibuang lewat jangkauan dari rambut gelap.
        cutout = _kill_hair_bg(cutout, original)

    # Tepi biner (0 -> 255 dalam 1 px) membuat siluet bergerigi dan menyisakan
    # rim abu tipis saat di-composite ke warna baru. Ramp-kan dulu baru
    # _decontaminate supaya piksel tepi mendapat warna foreground yang benar.
    cutout = _anti_alias(cutout)

    if defringe:
        cutout = _decontaminate(cutout, original)

    return _as_png_bytes(cutout)


def _white_body_ratio(cutout):
    """Rasio piksel 'kain terang' (putih/krem) pada area subjek opak.
    Kriteria: min channel >= 228, ATAU luminance >= 215 dengan kanal rendah
    (krem yang gagal lolos tes 'min>=228').
    """
    arr = np.asarray(cutout.convert("RGBA"), dtype=np.uint8)
    alpha = arr[..., 3]
    body = alpha > 200
    if body.sum() < 64:
        return 0.0
    rgb = arr[..., :3][body].astype(int)
    L = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    maxc = rgb.max(axis=1)
    minc = rgb.min(axis=1)
    sat = np.where(maxc > 0, (maxc - minc) / np.maximum(maxc, 1) * 255, 0)
    whiteish = (rgb.min(axis=1) >= 228) | ((L >= 215) & (sat <= 65))
    return float(whiteish.sum() / body.sum())


def _bg_lightness(cutout, original):
    """Kecerahan (0-255) rata-rata area yang terhapus (background)."""
    alpha = np.asarray(cutout.convert("RGBA"), dtype=np.uint8)[..., 3] / 255.0
    bg_mask = alpha < 0.15
    if bg_mask.sum() < 64:
        return 0.0
    colors = np.asarray(original.convert("RGB"), dtype=np.float32)[..., :3][bg_mask]
    return float((colors.sum(axis=1) / 3).mean())


def _bg_flatness(cutout, original):
    """Rata-rata simpangan (std) luminance background. Nilai kecil = bg rata."""
    alpha = np.asarray(cutout.convert("RGBA"), dtype=np.uint8)[..., 3] / 255.0
    bg_mask = alpha < 0.15
    if bg_mask.sum() < 64:
        return float("inf")
    rgb = np.asarray(original.convert("RGB"), dtype=np.float32)[..., :3][bg_mask]
    L = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    return float(L.std())


def _floor_trim(cutout, original, horizon_ratio=0.55, light_low=160, light_high=245, sat_max=36, texture_max=14, edge_thr=1.5, erode=3, sigma=1.5, tint_max=3):
    """Hapus 'lantai/permukaan' di bagian bawah yang tetap opak (artifact
    model, membuat hasil tampak seperti original).

    Pemisahan dinding vs kemeja putih memakai tiga hal:

0. GATE DINDING HANGAT: floor_trim hanya jalan bila warna dinding di
   bawah horizon (yang sudah dihapus model) terbukti hangat (p75 tint
   <= -5). Tanpa itu warna dinding & kemeja netral tak terbedakan dan
   fungsi MENGUNDUR DIRI (bocor > kemeja terpotong).
1. TINT WARNA: dinding/lantai cenderung hangat (R > B, mis. krem/putih
   kekuningan), kemeja putih di cahaya dalam ruangan cenderung dingin
   (B > R). Piksel 'floor-like' harus hangat-netral (B-R <= thr adaptif).
   Kemeja otomatis keluar dari kandidat sehingga sinar tak bisa
   memotongnya berapa pun caranya.
    2. SINAR HORIZONTAL per baris: dari tepi kiri/kanan, baris dipangkas
       sejauh piksel floor-like BERKELANJUTAN -- sinar berhenti di garis
       tepi objek (gradient luminance > edge_thr) atau di piksel non-floor-like
       pertama (mis. celah transparan hasil model). Tanpa syarat kontinuitas,
       sinar menyeberangi celah dinding yang sudah transparan lalu memotong
       interior kemeja di belakangnya.

    Sinar hanya mendatar sehingga TIDAK BISA memanjat vertikal ke dalam
    siluet subjek; baris tanpa barier sama sekali dilewati (aman: bocor
    tipis lebih baik daripada kemeja terpotong).
    """
    arr = np.asarray(cutout.convert("RGBA"), dtype=np.uint8).copy()
    alpha = arr[..., 3].astype(np.int32)
    H, W = alpha.shape
    orig = np.asarray(original.convert("RGB"), dtype=np.uint8).copy()
    if orig.shape[:2] != (H, W):
        orig = np.asarray(Image.fromarray(orig).resize((W, H)), dtype=np.uint8).copy()

    L = 0.299 * orig[..., 0] + 0.587 * orig[..., 1] + 0.114 * orig[..., 2]
    mx = orig.max(2).astype(int)
    mn = orig.min(2).astype(int)
    neutral = (mx - mn) < sat_max
    tint = orig[..., 2].astype(int) - orig[..., 0].astype(int)

    # Ambang tint adaptif: pakai warna dinding yang SUDAH dihapus model di
    # bawah horizon sebagai referensi (dinding putih biasanya hangat,
    # B-R jauh negatif). Kemeja netral (B-R ~ 0..+3) akan berada di atas
    # ambang dan otomatis terlindungi walau terang/landai.
    #
    # TANPA bukti warna dinding yang cukup hangat, floor_trim MENGUNDUR
    # DIRI: dinding netral (B-R ~ -4) tak bisa dibedakan dari kemeja putih
    # netral (B-R ~ 0) dengan kriteria warna, dan sinar horizontal akan
    # memotong kemeja yang menyentuh tepi foto. Bocor sedikit dinding lebih
    # baik daripada kemeja terpotong.
    horizon = int(H * horizon_ratio)
    ref = (alpha < 10) & (L >= 150)
    ref[:horizon] = False
    if int(ref.sum()) < 512:
        return Image.fromarray(arr, "RGBA")
    wall_tint = float(np.percentile(tint[ref], 75))
    if wall_tint > -5:
        return Image.fromarray(arr, "RGBA")
    thr = float(min(tint_max, wall_tint + 4))
    warm = tint <= thr

    mu = ndimage.uniform_filter(L, size=7)
    var = ndimage.uniform_filter(L * L, size=7) - mu * mu
    flat = np.sqrt(np.maximum(var, 0)) < texture_max

    opaque = alpha > 200
    criteria = opaque & neutral & warm & (L >= light_low) & (L <= light_high) & flat
    floor_like = criteria.copy()
    floor_like[:horizon] = False
    if not floor_like.any():
        return Image.fromarray(arr, "RGBA")

    # barier: garis tepi objek pada orisinal (lengan/kemeja vs dinding/lantai)
    Ls = ndimage.gaussian_filter(L.astype(float), sigma=sigma)
    gy, gx = np.gradient(Ls)
    barrier = np.hypot(gx, gy) > edge_thr

    trim = np.zeros((H, W), dtype=bool)
    cols = np.arange(W)
    for y in range(horizon, H):
        fl = floor_like[y]
        if not fl.any():
            continue
        # sinar HANYA boleh menempuh piksel floor-like berkelanjutan dari tepi:
        # barier ATAU piksel non-floor-like pertama menghentikannya. Tanpa
        # syarat kontinuitas ini, sinar menyeberangi celah transparan (dinding
        # yang sudah dihapus model) lalu masuk ke kemeja landai & memangkasnya
        # sampai menemukan lipatan kain.
        block = barrier[y] | ~fl
        idx = np.flatnonzero(block)
        if idx.size == 0:
            continue
        left_stop = int(idx[0])
        right_stop = int(idx[-1])
        row = (cols < left_stop) | (cols > right_stop)
        trim[y] = fl & row

    if erode > 0:
        trim = ndimage.binary_erosion(trim, np.ones((3, 3), bool), iterations=erode, border_value=1)

    alpha[trim] = 0
    arr[..., 3] = alpha.astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def _skip_matting(white_ratio, bg_lightness, bg_std, ratio=0.25):
    """Lewati alpha matting bila tidak akan membantu (atau malah merusak):

    - subjek didominasi kain terang (putih/krem),
    - background terang dan rata (dinding/studio/sky): kontras rendah membuat
      matting menebak-nebak -> tepi jadi bergerigi. Model mask + decontaminate
      warna memberi kemasan yang lebih bersih di kasus ini.

    Semua metrik dihitung pemanggil sekali lalu dipakai bersama untuk report.
    """
    if white_ratio >= ratio:
        return True
    if (white_ratio >= 0.10) and (bg_lightness >= 200):
        return True
    if (bg_lightness >= 195) and (bg_std <= 40):
        return True
    return False


def _tighten_boundary(a, original):
    """Persempit pita alpha 'kabut' di tepi memakai panduan warna asli.

    Model (birefnet) memberi alpha 25-160 selama 14-44 px di batas
    rambut-dinding (foto aslinya pun blur di sana) -> di background baru
    terlihat seperti voile/kabut tipis ("rambut mencair").

    Panduan per piksel dari foto asli:
    - BRIGHT & NEUTRAL (L>=155, sat<=45) = dinding/lantai terlihat di balik
      pita -> alpha ditekan ke ~0 (kabut hilang, tepi rambut tegas).
    - DARK atau SATURATED dengan alpha sudah >90 = rambut/kulit kaya sinyal
      -> alpha diperkuat (rambut solid tak menembus bg).
    Sisi kulit pucat (L terang tapi jenuh warna) tidak termasuk kategori
    manapun sehingga tepi wajah tidak ikut dipangkas.
    """
    orig = np.asarray(original.convert("RGB"), dtype=np.float32)
    if orig.shape[:2] != a.shape:
        resized = Image.fromarray(orig.astype(np.uint8)).resize(
            (a.shape[1], a.shape[0]), Image.LANCZOS
        )
        orig = np.asarray(resized, dtype=np.float32)
    L = 0.299 * orig[..., 0] + 0.587 * orig[..., 1] + 0.114 * orig[..., 2]
    sat = orig.max(2) - orig.min(2)

    out = a.astype(np.float32)
    band = (out > 22) & (out < 246)
    bg_like = band & (L >= 155) & (sat <= 45)
    fg_like = band & (out > 90) & ((L <= 150) | (sat >= 70))
    out[bg_like] = 0.0
    out[fg_like] = np.minimum(255.0, out[fg_like] * 2.2)
    out[out < 22] = 0
    return np.clip(out, 0, 255).astype(np.uint8)


def _kill_bg_fringe(cutout, original, tol=34, near=7, min_alpha=10,
                    protect_area=2000, protect_dilate=9):
    """Buang sisa warna background (fringe) yang menempel di tepi siluet.

    Model menyisakan 1-7 px warna background menempel di batas subjek:
    pita terang di sekeliling rambut (dinding menembus rambut tipis -> jadi
    pita abu di mahkota), sisa poster/dinding di tepi leher, dan sejenisnya.
    Semuanya punya satu ciri: warnanya MIRIP piksel transparan terdekat
    (background setempat, jarak <= tol px per kanal).

    Empat syarat pemisah, semuanya diuji lewat ablation:
    - referensi warna background dihitung SEKALI dari mask awal
      (alpha < 10), bukan tiap piksel yang baru dibunuh. Bila referensinya
      ikut digeser, gradasi rambut gelap -> ikut dianggap background dan
      rambut terkikis bertubi-tubi;
    - KAIN TERANG-NETRAL BESAR dilindungi (komponen >= protect_area px,
      radius protect_dilate). Warna kemeja putih sering sama persis dengan
      dinding, jadi pemisah warna saja tak cukup. Tanpa proteksi ini tepi
      baju terpotong ~4.400 px; tanpa proteksi kulit, tepi wajah terkikis
      ~350 px (itu sebabnya kulit ikut dikecualikan);
    - hanya piksel yang searah terangnya dengan background: lubang kecil
      di dalam rambut punya warna mirip rambut, jadi tanpa batas ini
      lubangnya melebar ke rambut (78 px rambut gelap terkikis);
    - piksel harus menyentuh zona <= near px dari transparan.
    Iterasi TIDAK dipakai: iterasi ke-3 memperdalam gigitan rambut
    gelap jadi 148 px tanpa memperbaiki sisa di leher (164 -> 166 px).
    """
    arr = np.asarray(cutout.convert("RGBA")).astype(np.float32)
    orig = np.asarray(original.convert("RGB"), dtype=np.float32)
    if orig.shape[:2] != arr.shape[:2]:
        resized = Image.fromarray(orig.astype(np.uint8)).resize(
            (arr.shape[1], arr.shape[0]), Image.LANCZOS
        )
        orig = np.asarray(resized, dtype=np.float32)
    alpha = arr[..., 3]
    L = 0.299 * orig[..., 0] + 0.587 * orig[..., 1] + 0.114 * orig[..., 2]
    sat = orig.max(2) - orig.min(2)
    R, G, B = orig[..., 0], orig[..., 1], orig[..., 2]
    skin = (R - B >= 25) & (R - G >= 15) & (sat <= 90)

    init_tr = alpha < 10
    if not init_tr.any():
        return cutout
    _, (iy, ix) = ndimage.distance_transform_edt(~init_tr, return_indices=True)
    dist_bg = np.abs(orig - orig[iy, ix]).max(-1)
    near_tr = ndimage.binary_dilation(
        init_tr, ndimage.generate_binary_structure(2, 1), iterations=near
    )
    bg_L = float(np.median(L[init_tr]))
    if bg_L >= 140:
        lum_ok = L >= 110
    elif bg_L <= 110:
        lum_ok = L <= 145
    else:
        lum_ok = np.ones(L.shape, bool)

    protect = np.zeros(alpha.shape, bool)
    bright = (alpha >= 246) & (L >= 165) & (sat <= 40)
    lbl, n = ndimage.label(bright, np.ones((3, 3), bool))
    if n:
        sizes = ndimage.sum(bright, lbl, range(1, n + 1))
        big = np.zeros(n + 1, bool)
        big[1:] = sizes >= protect_area
        protect = big[lbl]
        if protect_dilate:
            protect = ndimage.binary_dilation(
                protect, np.ones((3, 3), bool), iterations=protect_dilate
            )

    kill = ((alpha >= min_alpha) & near_tr & (dist_bg <= tol) & lum_ok
            & ~protect & ~skin)
    if not kill.any():
        return cutout
    arr[..., 3][kill] = 0.0
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")


def _kill_hair_bg(cutout, original, near=12, tol=40, tr_near=14, hair_L=90,
                  min_L=115, min_alpha=10, protect_area=2000, protect_dilate=9):
    """Buang sisa background yang menempel di mahkota/sela rambut.

    _kill_bg_fringe menjangkau hanya `near=7` px dari piksel transparan, tapi
    pita sisa dinding di mahkota membentang ~11 px dari batas mask (pada foto
    baju-putih: y=110..118 masih alpha 255 berwarna dinding, jarak 9-11 px
    dari transparan) sehingga lolos. Memperbesar `near` _kill_bg_fringe
    sendiri tak efektif karena jangkauannya diukur dari transparan, sedangkan
    sisa dinding itu justru TERSEMBUNYI di dalam massa rambut.

    Bedanya di sini: syarat jangkauan diganti jadi **<= near px dari inti
    rambut gelap** (alpha>=200 & L<=hair_L). Pita dinding selalu bersentuhan
    dengan rambut gelap yang menopangnya, jadi jangkauannya cukup sempit
    tapi pasti kena; baju putih di bawah leher jauh dari rambut dan ikut
    terlindungi oleh `protect` (komponen terang-netral besar).

    Pemisah lain yang sama dengan _kill_bg_fringe:
    - warna harus mirip background setempat (dist_bg ke piksel transparan
      terdekat, referensi dihitung SEKALI dari mask awal);
    - hanya piksel yang LEBIH TERANG dari rambut (min_L): rambut gelap
      (L~50) otomatis selamat, jadi batang rambut tak pernah terkikis;
    - kulit dikecualikan (highlight pipi bisa kebetulan mirip warna dinding);
    - komponen terang-netral besar (kemeja putih) dikecualikan + didilate;
    - piksel juga harus <= tr_near px dari transparan. Syarat ini yang
      mencegah gigitan ke dalam: highlight rambut terkena cahaya di tengah
      massa rambut punya warna mirip dinding, tapi jaraknya jauh dari batas
      luar (ablation: tanpa syarat ini 201 px rambut dalam ikut terbuang
      dan mahkota berlubang merah).
    """
    arr = np.asarray(cutout.convert("RGBA")).astype(np.float32)
    orig = np.asarray(original.convert("RGB"), dtype=np.float32)
    if orig.shape[:2] != arr.shape[:2]:
        resized = Image.fromarray(orig.astype(np.uint8)).resize(
            (arr.shape[1], arr.shape[0]), Image.LANCZOS
        )
        orig = np.asarray(resized, dtype=np.float32)
    alpha = arr[..., 3]
    L = 0.299 * orig[..., 0] + 0.587 * orig[..., 1] + 0.114 * orig[..., 2]
    sat = orig.max(2) - orig.min(2)
    R, G, B = orig[..., 0], orig[..., 1], orig[..., 2]
    skin = (R - B >= 25) & (R - G >= 15) & (sat <= 90)

    init_tr = alpha < 10
    hair_core = (alpha >= 200) & (L <= hair_L)
    if not init_tr.any() or not hair_core.any():
        return cutout
    _, (iy, ix) = ndimage.distance_transform_edt(~init_tr, return_indices=True)
    dist_bg = np.abs(orig - orig[iy, ix]).max(-1)
    dist_hair = ndimage.distance_transform_edt(~hair_core)
    near_tr = ndimage.binary_dilation(
        init_tr, ndimage.generate_binary_structure(2, 1), iterations=tr_near
    )

    protect = np.zeros(alpha.shape, bool)
    bright = (alpha >= 246) & (L >= 165) & (sat <= 40)
    lbl, n = ndimage.label(bright, np.ones((3, 3), bool))
    if n:
        sizes = ndimage.sum(bright, lbl, range(1, n + 1))
        big = np.zeros(n + 1, bool)
        big[1:] = sizes >= protect_area
        protect = big[lbl]
        if protect_dilate:
            protect = ndimage.binary_dilation(
                protect, np.ones((3, 3), bool), iterations=protect_dilate
            )

    kill = ((alpha >= min_alpha) & (dist_hair <= near) & near_tr
            & (dist_bg <= tol) & (L >= min_L) & ~protect & ~skin)
    if not kill.any():
        return cutout
    arr[..., 3][kill] = 0.0
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")


def _refine_edges(cutout, original=None, erode_px=0, blur_r=0, trim=22, despeckle=True):
    """Rapikan tepi mask non-matting (baju putih dkk.) jadi membenam-halus:

    1. gaussian blur sesuai ukuran gambar -> buang gerigi/tepi 'potongan'
       (radius otomatis bila blur_r=0),
    2. dipadatkan: interior alpha >= 128 -> 255 (opak penuh), alpha < trim -> 0,
    3. _tighten_boundary (bila original tersedia): buang kabut tepi
       berpandu warna asli -- lihat docstringnya,
    4. supersample LANCZOS -> ramp kiri-halus yang mulus.

    Tidak menghapus tekstur/keras seperti threshold biner; hanya menyentuh
    kanal alpha. Warna dibereskan _decontaminate setelahnya.
    """
    arr = np.array(cutout.convert("RGBA"), dtype=np.uint8).copy()
    gray = Image.fromarray(arr[..., 3])
    w, h = gray.size

    if blur_r <= 0:
        blur_r = min(5.0, max(2.0, round(max(w, h) * 0.0035)))
    a = np.array(gray.filter(ImageFilter.GaussianBlur(blur_r)), dtype=np.uint8).copy()

    interior = a >= 128
    a = np.where(interior, 255, a)
    a = np.where(a < trim, 0, a)

    if original is not None:
        a = _tighten_boundary(a, original)

    if erode_px > 0:
        a = np.array(
            Image.fromarray(a).filter(ImageFilter.MinFilter(2 * erode_px + 1))
        ).copy()

    if despeckle:
        a_img = Image.fromarray(a)
        big = a_img.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
        a = np.array(
            big.resize((w, h), Image.Resampling.LANCZOS), dtype=np.uint8
        ).copy()
        a = np.where(a < trim, 0, a)

    # Pangkas 'rok' alpha rendah yang mepet daerah transparan (radius 3 px,
    # alpha < 70). Rok ini tak terlihat di latar gelap, tapi di latar
    # putih/terang (atau checkerboard pratinjau) piksel campuran pucat
    # membentuk 'pinggiran putih' tipis di sekitar rambut/objek. Sisa
    # ramp alpha 70-255 tetap ada sehingga tepi tetap halus.
    # Iterasi diperlukan: mematikan satu lapis menciptakan lapis
    # 'mepet-transparan' baru di belakangnya (sekali jalan hanya
    # menggeser garis depan, tak menghapus roknya).
    if (a == 0).any():
        for _ in range(8):
            d0 = ndimage.distance_transform_edt(a != 0)
            skirt = (a > 0) & (a < 70) & (d0 <= 3)
            if not skirt.any():
                break
            a[skirt] = 0

    arr[..., 3] = a
    return Image.fromarray(arr, "RGBA")


def _anti_alias(cutout, sigma=None):
    """Ramp-kan tepi mask jadi anti-alias 2-4 px tanpa menggeser siluet.

    `GaussianBlur` bersifat simetris sehingga kontur 50% alpha tetap berada di
    batas yang sama -- siluet tidak menyusut/membengkak, hanya tepinya yang
    berubah dari tangga 1 px (0 -> 255) menjadi landai.

    sigma diskalakan dengan ukuran gambar (foto 4000 px butuh ramp lebih tebal
    daripada foto 400 px agar terlihat sama halusnya), dijepit 0.8-1.8 px.

    Dipanggil SETELAH _kill_bg_fringe (mask sudah final) dan SEBELUM
    _decontaminate, karena piksel ramp yang alpha-nya kini 30-220 justru yang
    paling butuh estimasi warna foreground -- kalau didekontaminasi duluan,
    warnanya dihitung dari mask biner dan rim abu balik lagi.
    """
    arr = np.array(cutout.convert("RGBA"), dtype=np.uint8).copy()
    alpha = arr[..., 3]

    if not (alpha > 0).any():
        return cutout  # mask kosong, tak ada tepi untuk diramp-kan

    if sigma is None:
        h, w = alpha.shape
        sigma = float(np.clip(max(w, h) / 1400.0, 0.8, 1.8))

    # Blur pada uint8 L (mode yang didukung ImageFilter) -- presisi 8 bit sudah
    # cukup karena hanya 1 tingkat transisi yang sedang dihaluskan.
    soft = np.array(
        Image.fromarray(alpha).filter(ImageFilter.GaussianBlur(sigma)),
        dtype=np.uint8,
    )

    # Jaga interior benar-benar opak: piksel yang jauh dari tepi sudah pasti
    # 255 setelah blur, tapi mask biner dengan lubang kecil bisa tertarik turun.
    # Erosi 2*sigma menandai 'jantung' subjek yang wajib tetap 255.
    core = ndimage.binary_erosion(
        alpha >= 250, np.ones((3, 3), bool), iterations=max(1, int(round(2 * sigma)))
    )
    soft[core] = 255

    arr[..., 3] = soft
    return Image.fromarray(arr, "RGBA")


def _decontaminate(cutout, original):
    """Estimasi warna foreground sebenarnya dari alpha FINAL, menggantikan
    un-mix global (defringe) yang salah besar.

    Latar belakang: pass-1 rembg (naive_cutout) mem-blend RGB piksel semi
    ke hitam (Image.composite menuju gambar transparan), sehingga tepi rambut
    tersimpan mendekati hitam. Un-mix global `fg=(rgb-(1-a)*bg)/a` dengan
    estimasi bg median justru mempergelapkan lagi (rgb sudah bukan composite
    asli) -> hasil akhir rambut mencair/menyatu ke background.

    `estimate_foreground_ml` (pymatting) menyelesaikan I = a*F + (1-a)*B
    per piksel dengan model latar halus, menghasilkan warna F yang benar
    untuk piksel semi -- warna rambut/kain utuh saat di-composite ke warna
    background baru. Piksel opak (a=1) mengembalikan warna orisinal apa
    adanya.
    """
    arr = np.asarray(cutout.convert("RGBA"), dtype=np.float32)
    alpha = arr[..., 3] / 255.0
    if not (alpha.max() > 0):
        return cutout

    img = np.asarray(original.convert("RGB"), dtype=np.float32) / 255.0
    if img.shape[:2] != alpha.shape:
        resized = Image.fromarray((img * 255).astype(np.uint8)).resize(
            (alpha.shape[1], alpha.shape[0]), Image.LANCZOS
        )
        img = np.asarray(resized, dtype=np.float32) / 255.0

    fg = estimate_foreground_ml(img, alpha)
    out = np.concatenate([np.clip(fg, 0.0, 1.0) * 255.0, arr[..., 3:4]], axis=-1)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA")


def _coerce_rgb(image):
    if image.mode in ("RGBA", "P", "LA", "L"):
        image = image.convert("RGBA")
    if image.mode == "CMYK":
        image = image.convert("RGB")
    return image


def _as_png_bytes(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer.getvalue()