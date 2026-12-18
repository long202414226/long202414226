import math
import numpy as np
import sounddevice as sd
from scipy.signal import butter, lfilter, hilbert
from scipy.signal.windows import tukey
from gpiozero import OutputDevice


# === BƯỚC 1: CẤU HÌNH THAM SỐ ===
def tao_cau_hinh():
    return {
        # Phần cứng chuyển mạch (Raspberry Pi 5)
        "gpio_chuyen_mach": 27,        # BCM GPIO 27 (chân vật lý 13 trên header 40-pin, không dùng chân 11)
        "kich_muc_cao": True,          # True: 3.3V -> PHÁT | False: 0V -> PHÁT (Active-LOW)
        "thiet_bi_am_thanh": None,     # None: thiết bị mặc định, hoặc điền index/tên card USB

        # Tham số tín hiệu LFM & môi trường
        "fs": 96000,
        "dt": 0.08,                    # Độ rộng xung 80 ms (7680 mẫu)
        "f_thap": 12000,               # Tần số thấp chirp (12 kHz)
        "f_cao": 14000,                # Tần số cao chirp (14 kHz)
        "c_am": 343.0,                 # Vận tốc âm trong không khí (m/s); đổi nếu thử dưới nước
        "frame_size": 256,             # Kích thước khung đọc/phát (~2.67 ms)
        "alpha_tukey": 0.3,            # Cửa sổ Tukey 30%
        "bien_do_phat": 0.9,

        # Quy ước mốc phát & hiệu chuẩn khoảng cách
        "x_phat_quy_uoc": 1,           # Mốc phát quy ước (1-based)
        "offset_mau_he_thong": 0,      # Trừ tổng độ trễ nền (mẫu) sau khi hiệu chuẩn thực tế
        "t_cho": 2.5,                  # Thời gian chờ tối đa mỗi lượt (giây)

        # Bộ lọc thông dải [11.5 kHz - 14.5 kHz] & ngưỡng phát hiện
        "bien_loc_hz": 500,
        "bac_loc": 4,
        "noise_floor_init": 0.02,      # Điều chỉnh theo độ lợi micro thực tế
        "nguong_hinh_dang": 0.30,
        "nguong_bien_do_min": 0.05,    # Điều chỉnh theo độ lợi micro thực tế
        "he_so_noise": 3.5,

        # Thời gian chuyển mạch & ổn định giữa các lượt
        "thoi_gian_xa_dem": 0.045,     # Giữ mạch ở PHÁT ~45 ms cho Up-Chirp thoát hết khỏi DAC USB
        "thoi_gian_on_dinh_thu": 0.015,# Chờ thêm ~15 ms sau khi lật về THU cho mạch ổn định
        "min_gap_sau_phat": 0.0,       # Khoảng che bổ sung sau pha phát (giây), đặt 0 nếu đã xả đệm
        "so_khung_moi": 15,            # Số khung làm nóng luồng ban đầu (~40 ms)
        "thoi_gian_nghi_luot": 0.12,   # Nghỉ 120 ms (45 khung) > 80 ms cooldown của khối thu
    }


# === BƯỚC 2: KHỞI TẠO CHÂN GPIO CHUYỂN MẠCH ==
def khoi_tao_gpio(cfg):
    return OutputDevice(
        cfg["gpio_chuyen_mach"],
        active_high=cfg["kich_muc_cao"],
        initial_value=True,            # Mặc định bắt đầu ở trạng thái PHÁT
    )


# === BƯỚC 3: TẠO TÍN HIỆU MẪU LFM & FFT GIẢI TÍCH TIỀN XỬ LÝ ===
def tao_tin_hieu_lfm(cfg):
    fs = cfg["fs"]
    dt = cfg["dt"]
    f_thap = cfg["f_thap"]
    f_cao = cfg["f_cao"]
    frame_size = cfg["frame_size"]

    N = round(dt * fs)                 # 7680 mẫu
    t = np.arange(N, dtype=np.float64) / fs
    win = tukey(N, alpha=cfg["alpha_tukey"])

    # Up-Chirp để PHÁT, Down-Chirp để khớp lọc bắt phản hồi
    up_chirp = np.sin(
        2.0 * np.pi * (f_thap * t + 0.5 * ((f_cao - f_thap) / dt) * (t ** 2))
    ) * win
    down_chirp = np.sin(
        2.0 * np.pi * (f_cao * t + 0.5 * ((f_thap - f_cao) / dt) * (t ** 2))
    ) * win

    h_down = down_chirp[::-1].copy()
    norm_down = float(np.linalg.norm(h_down))

    # Tiền xử lý Hilbert và FFT của bộ lọc 1 lần duy nhất -> hết méo biên & giảm 5 xuống 2 FFT
    h_analytic = hilbert(h_down)
    len_full = (N - 1 + frame_size) + N - 1
    n_fft = 1 << (len_full - 1).bit_length()   # 16384
    H_DOWN_FFT = np.fft.fft(h_analytic, n_fft)

    # Độn số 0 cho tròn bội số frame_size (30 * 256 = 7680 -> n_pad = 0)
    n_pad = int(math.ceil(N / frame_size) * frame_size - N)
    tx_up_buf = np.concatenate(
        (cfg["bien_do_phat"] * up_chirp, np.zeros(n_pad, dtype=np.float64))
    ).astype(np.float32)

    zero_frame = np.zeros((frame_size, 1), dtype=np.float32)

    return {
        "N": N,
        "norm_down": norm_down,
        "n_fft": n_fft,
        "H_DOWN_FFT": H_DOWN_FFT,
        "tx_up_buf": tx_up_buf,
        "len_tx": len(tx_up_buf),
        "zero_frame": zero_frame,
    }


# === BƯỚC 4: THIẾT KẾ BỘ LỌC THÔNG DẢI ===
def tao_bo_loc_thong_dai(cfg):
    nyq = cfg["fs"] / 2.0
    f_low = (cfg["f_thap"] - cfg["bien_loc_hz"]) / nyq
    f_high = (cfg["f_cao"] + cfg["bien_loc_hz"]) / nyq

    b, a = butter(cfg["bac_loc"], [f_low, f_high], btype="bandpass")
    zf_init = np.zeros(max(len(a), len(b)) - 1, dtype=np.float64)

    return {"b": b, "a": a, "zf_init": zf_init}


# === BƯỚC 5: KHỞI TẠO TRẠNG THÁI HỆ THỐNG ===
def khoi_tao_trang_thai(cfg, bo_loc, tin_hieu):
    fs = cfg["fs"]
    frame_size = cfg["frame_size"]

    so_khung_xa_dem = math.ceil((cfg["thoi_gian_xa_dem"] * fs) / frame_size)
    so_khung_on_dinh_thu = math.ceil((cfg["thoi_gian_on_dinh_thu"] * fs) / frame_size)
    so_khung_cho_thu = so_khung_xa_dem + so_khung_on_dinh_thu
    moc_lat_ve_thu = so_khung_on_dinh_thu
    so_khung_nghi_luot = math.ceil((cfg["thoi_gian_nghi_luot"] * fs) / frame_size)

    return {
        "luot": 0,
        "trang_thai": "PHAT",          # Trạng thái bắt đầu là PHÁT ("PHAT" | "CHO_TAT_AM" | "THU")
        "cursor_doc": 0,
        "tx_idx": 0,
        "cooldown_frames": 0,
        "so_mau_thu": 0,
        "co_overflow_luot": False,

        "zf": bo_loc["zf_init"].copy(),
        "prev_tail": np.zeros(tin_hieu["N"] - 1, dtype=np.float64),
        "noise_floor": cfg["noise_floor_init"],

        "x_phat": cfg["x_phat_quy_uoc"],
        "da_bat_thu": False,
        "kq_vi_tri": 0,
        "env_thu": 0.0,
        "ncc_thu": 0.0,

        "max_samples": round(cfg["t_cho"] * fs),
        "min_gap_samples": tin_hieu["len_tx"] + round(cfg["min_gap_sau_phat"] * fs),
        "so_khung_cho_thu": so_khung_cho_thu,
        "moc_lat_ve_thu": moc_lat_ve_thu,
        "so_khung_nghi_luot": so_khung_nghi_luot,
    }


# === BƯỚC 6: MỞ LUỒNG ÂM THANH ===
def mo_luong_am_thanh(cfg):
    return sd.Stream(
        device=cfg["thiet_bi_am_thanh"],
        samplerate=cfg["fs"],
        blocksize=cfg["frame_size"],
        channels=1,
        dtype="float32",
        latency="low",
    )


# === BƯỚC 7: MỒI BỘ ĐỆM & LÀM NÓNG LUỒNG ÂM THANH ===
def moi_luong_am_thanh(stream, zero_frame, so_khung_moi):
    frame_size = zero_frame.shape[0]
    stream.write(zero_frame)
    stream.write(zero_frame)
    for _ in range(so_khung_moi):
        stream.read(frame_size)
        stream.write(zero_frame)


# === BƯỚC 8: KHỞI ĐỘNG LƯỢT ĐO MỚI & GIỮ/LẬT MẠCH SANG PHÁT ===
def bat_dau_luot_moi(cong_tac, state, bo_loc, tin_hieu, cfg):
    state["luot"] += 1
    state["cursor_doc"] = 0
    state["tx_idx"] = 0
    state["cooldown_frames"] = 0
    state["so_mau_thu"] = 0
    state["co_overflow_luot"] = False

    state["zf"] = bo_loc["zf_init"].copy()
    state["prev_tail"] = np.zeros(tin_hieu["N"] - 1, dtype=np.float64)

    state["x_phat"] = cfg["x_phat_quy_uoc"]
    state["da_bat_thu"] = False
    state["kq_vi_tri"] = 0
    state["env_thu"] = 0.0
    state["ncc_thu"] = 0.0

    # Đảm bảo mạch đang ở nhánh PHÁT (lượt 1 vốn đã ở PHÁT từ lúc khởi tạo GPIO)
    cong_tac.on()
    state["trang_thai"] = "PHAT"


# === BƯỚC 9: ĐỌC KHUNG MICRO TRƯỚC, GHI KHUNG LOA SAU ===
def trao_doi_khung_am_thanh(stream, state, tin_hieu, frame_size):
    y_raw, overflowed = stream.read(frame_size)
    if overflowed:
        state["co_overflow_luot"] = True
        print("[Cảnh báo Khối Phát] Tràn bộ đệm âm thanh (overflow)!", flush=True)

    vua_het_phat = False
    if state["trang_thai"] == "PHAT":
        idx = state["tx_idx"]
        out_frame = tin_hieu["tx_up_buf"][idx : idx + frame_size].reshape(-1, 1)
        state["tx_idx"] += frame_size

        if state["tx_idx"] >= tin_hieu["len_tx"]:
            state["trang_thai"] = "CHO_TAT_AM"
            state["cooldown_frames"] = state["so_khung_cho_thu"]
            vua_het_phat = True
    else:
        out_frame = tin_hieu["zero_frame"]

    stream.write(out_frame)

    cursor_hien_tai = state["cursor_doc"]
    state["cursor_doc"] += frame_size
    y_moi = y_raw[:, 0].astype(np.float64)

    return y_moi, cursor_hien_tai, vua_het_phat


# === BƯỚC 10: XẢ ĐỆM DAC, LẬT MẠCH VỀ THU & XÓA NHIỄU ĐÓNG/NGẮT ===
def xu_ly_trang_thai_cho(cong_tac, state, bo_loc, tin_hieu):
    state["cooldown_frames"] -= 1

    # Sóng Up-Chirp đã thoát hết khỏi bộ đệm card âm thanh -> lật mạch về THU
    if state["cooldown_frames"] == state["moc_lat_ve_thu"]:
        cong_tac.off()

    # Mạch đã ổn định ở THU -> xóa sạch trạng thái lọc cũ và bắt đầu dò Down-Chirp
    if state["cooldown_frames"] <= 0:
        state["zf"] = bo_loc["zf_init"].copy()
        state["prev_tail"] = np.zeros(tin_hieu["N"] - 1, dtype=np.float64)
        state["so_mau_thu"] = 0
        state["trang_thai"] = "THU"


# === BƯỚC 11: DÒ ĐỈNH PHẢN HỒI DOWN-CHIRP ===
def phat_hien_lfm_rt(y_moi, cursor_hien_tai, bo_loc, tin_hieu, state, cfg):
    # 1. Lọc thông dải giữ trạng thái liên tục giữa các khung
    y_filt, state["zf"] = lfilter(bo_loc["b"], bo_loc["a"], y_moi, zi=state["zf"])

    # 2. Ghép đuôi khung trước với khung mới để tích chập 'valid' không đứt đoạn
    N = tin_hieu["N"]
    frame_size = cfg["frame_size"]
    len_tail = len(state["prev_tail"])
    y_comb = np.concatenate((state["prev_tail"], y_filt))
    state["prev_tail"] = y_comb[-(N - 1):].copy()
    state["so_mau_thu"] += frame_size

    # 3. Nén xung giải tích bằng FFT (không méo biên)
    corr_full = np.fft.ifft(np.fft.fft(y_comb, tin_hieu["n_fft"]) * tin_hieu["H_DOWN_FFT"])
    corr_analytic = corr_full[N - 1 : N - 1 + frame_size]

    norm_h = tin_hieu["norm_down"]
    env_raw = np.abs(corr_analytic)
    env = env_raw / (norm_h ** 2 + 1e-12)

    idx0 = int(np.argmax(env))
    max_env = float(env[idx0])
    median_env = float(np.median(env))

    # 4. Tính NCC (độ tương đồng hình dạng trong [0, 1]) tại đúng vị trí đỉnh
    seg = y_comb[idx0 : idx0 + N]
    norm_seg = float(np.linalg.norm(seg))
    ncc = float(env_raw[idx0] / (norm_seg * norm_h + 1e-12))

    # 5. So sánh ngưỡng biên độ & ngưỡng hình dạng
    nguong_bien_do = max(
        cfg["nguong_bien_do_min"], cfg["he_so_noise"] * state["noise_floor"]
    )
    co = (max_env > nguong_bien_do) and (ncc > cfg["nguong_hinh_dang"])

    # Vị trí mẫu bắt đầu xung Down-Chirp (1-based)
    idx = idx0 + 1
    vi_tri_bat_dau = (cursor_hien_tai - len_tail) + idx

    return co, vi_tri_bat_dau, max_env, median_env, ncc


# === BƯỚC 12: XÁC NHẬN CỰC ĐẠI ĐỈNH PHẢN HỒI ===
def cap_nhat_xac_nhan_dinh(state, co, vi_tri_bat_dau, max_env, ncc, min_gap_samples):
    if not state["da_bat_thu"]:
        if co and (vi_tri_bat_dau >= min_gap_samples):
            state["da_bat_thu"] = True
            state["kq_vi_tri"] = vi_tri_bat_dau
            state["env_thu"] = max_env
            state["ncc_thu"] = ncc
        return False

    # Đã bắt được phản hồi: tiếp tục cập nhật nếu khung sau còn cao hơn
    if co and (vi_tri_bat_dau >= min_gap_samples) and (max_env > state["env_thu"]):
        state["kq_vi_tri"] = vi_tri_bat_dau
        state["env_thu"] = max_env
        state["ncc_thu"] = ncc
        return False

    # Biên độ đã bắt đầu giảm -> đã qua cực đại thực, kết thúc sớm lượt đo
    return True


# === BƯỚC 13: CẬP NHẬT MỨC NHIỄU NỀN (DÙNG MEDIAN) ===
def cap_nhat_noise_floor(state, median_env, N):
    if state["so_mau_thu"] >= N:
        state["noise_floor"] = 0.95 * state["noise_floor"] + 0.05 * median_env


# === BƯỚC 14: TÍNH KHOẢNG CÁCH & IN KẾT QUẢ LƯỢT ===
def tinh_va_in_ket_qua(state, cfg):
    luot = state["luot"]
    x_phat = state["x_phat"]

    if state["co_overflow_luot"]:
        print(
            f"[Lượt {luot}] Bỏ qua kết quả do tràn bộ đệm âm thanh (overflow)!",
            flush=True,
        )
        return

    if state["da_bat_thu"]:
        hieu_mau = state["kq_vi_tri"] - x_phat - cfg["offset_mau_he_thong"]
        kq_kc = ((hieu_mau / cfg["fs"]) * cfg["c_am"]) / 2.0
        print(
            f"[Lượt {luot}] x(Phát-QƯ): {x_phat} | Thu: {state['kq_vi_tri']} "
            f"(Đỉnh={state['env_thu']:.4f}, NCC={state['ncc_thu']:.2f}) | "
            f"Hiệu: {hieu_mau} mẫu | KC: {kq_kc:.3f} m",
            flush=True,
        )
    else:
        print(
            f"[Lượt {luot}] Đã phát (QƯ={x_phat}) nhưng hết {cfg['t_cho']:.1f} s "
            f"chưa thấy phản hồi (noise={state['noise_floor']:.4f})",
            flush=True,
        )


# === BƯỚC 15: NGHỈ GIỮA HAI LƯỢT Ở TRẠNG THÁI THU ===
def nghi_giua_hai_luot(cong_tac, stream, zero_frame, so_khung_nghi_luot):
    cong_tac.off()
    frame_size = zero_frame.shape[0]
    for _ in range(so_khung_nghi_luot):
        stream.read(frame_size)
        stream.write(zero_frame)


# === BƯỚC 16: DỌN DẸP & TRẢ MẠCH VỀ TRẠNG THÁI AN TOÀN ===
def don_dep_he_thong(cong_tac):
    cong_tac.off()
    cong_tac.close()