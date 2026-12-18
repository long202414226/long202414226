from cac_buoc_phat_lfm import (
    tao_cau_hinh,
    khoi_tao_gpio,
    tao_tin_hieu_lfm,
    tao_bo_loc_thong_dai,
    khoi_tao_trang_thai,
    mo_luong_am_thanh,
    moi_luong_am_thanh,
    bat_dau_luot_moi,
    trao_doi_khung_am_thanh,
    xu_ly_trang_thai_cho,
    phat_hien_lfm_rt,
    cap_nhat_xac_nhan_dinh,
    cap_nhat_noise_floor,
    tinh_va_in_ket_qua,
    nghi_giua_hai_luot,
    don_dep_he_thong,
)


def main():
    cfg = tao_cau_hinh()
    cong_tac = khoi_tao_gpio(cfg)
    tin_hieu = tao_tin_hieu_lfm(cfg)
    bo_loc = tao_bo_loc_thong_dai(cfg)
    state = khoi_tao_trang_thai(cfg, bo_loc, tin_hieu)

    print(
        f"Khối phát LFM (GPIO {cfg['gpio_chuyen_mach']} | "
        f"Bắt đầu: {state['trang_thai']} | "
        f"QƯ x_phat={cfg['x_phat_quy_uoc']} | frame={cfg['frame_size']}) bắt đầu...",
        flush=True,
    )

    try:
        with mo_luong_am_thanh(cfg) as stream:
            moi_luong_am_thanh(stream, tin_hieu["zero_frame"], cfg["so_khung_moi"])

            while True:
                bat_dau_luot_moi(cong_tac, state, bo_loc, tin_hieu, cfg)

                while state["cursor_doc"] < state["max_samples"]:
                    y_moi, cursor_hien_tai, vua_het_phat = trao_doi_khung_am_thanh(
                        stream, state, tin_hieu, cfg["frame_size"]
                    )

                    if state["trang_thai"] == "PHAT" or vua_het_phat:
                        continue

                    if state["trang_thai"] == "CHO_TAT_AM":
                        xu_ly_trang_thai_cho(cong_tac, state, bo_loc, tin_hieu)
                        continue

                    co, vi_tri_bat_dau, max_env, median_env, ncc = phat_hien_lfm_rt(
                        y_moi, cursor_hien_tai, bo_loc, tin_hieu, state, cfg
                    )

                    if cap_nhat_xac_nhan_dinh(
                        state, co, vi_tri_bat_dau, max_env, ncc, state["min_gap_samples"]
                    ):
                        break

                    if (not state["da_bat_thu"]) and (not co):
                        cap_nhat_noise_floor(state, median_env, tin_hieu["N"])

                tinh_va_in_ket_qua(state, cfg)
                nghi_giua_hai_luot(
                    cong_tac, stream, tin_hieu["zero_frame"], state["so_khung_nghi_luot"]
                )

    except KeyboardInterrupt:
        print("\nĐã dừng Khối phát LFM và đóng thiết bị âm thanh an toàn.")
    finally:
        don_dep_he_thong(cong_tac)


if __name__ == "__main__":
    main()