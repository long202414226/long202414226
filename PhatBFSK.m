clear; clc; close all;

fs         = 48000;
dt         = 0.06;              % Độ rộng xung 60 ms (2880 mẫu)
f_thap     = 15000;             % Tần số thấp chirp (15 kHz)
f_cao      = 17000;             % Tần số cao chirp (17 kHz)
frame_size = 256;               % Kích thước mỗi khung phát (~5.33 ms)

N       = round(dt * fs);
t_chirp = (0 : N - 1)' / fs;

% Cửa sổ Tukey 30%
win     = ones(N, 1);
n_taper = round(0.15 * N);
tap     = 0.5 * (1 - cos(pi * (0 : n_taper - 1)' / n_taper));
win(1 : n_taper)               = tap;
win(end - n_taper + 1 : end)   = flipud(tap);

up_chirp = sin(2 * pi * (f_thap * t_chirp + 0.5 * ((f_cao - f_thap) / dt) * t_chirp.^2)) .* win;

Rb    = 200;                    % Tốc độ bit (bps)
f0    = 17000;                  % Tần số bit 0 (Hz)
f1    = 17500;                  % Tần số bit 1 (Hz)
N_bit = round(fs / Rb);         % Số mẫu mỗi bit (240 mẫu)

z  = 250;
ze = zeros(z, 1);               % Sửa thành vector cột (250x1) để ghép dọc được với up_chirp

deviceWriter = audioDeviceWriter('SampleRate', fs);
cleanupObj   = onCleanup(@() release(deviceWriter));

while true
    txt = input('\nNhập văn bản cần phát (gõ "exit" để thoát): ', 's');

    if isempty(txt)
        continue;
    end
    if strcmpi(strtrim(txt), 'exit')
        break;
    end

    bits = text2bits(txt);

    % Điều chế 2-FSK pha liên tục
    f_symbol = f0 + (f1 - f0) * double(bits(:));
    f_inst   = repelem(f_symbol, N_bit);
    phase    = 2 * pi * cumsum(f_inst) / fs;
    tx_fsk   = cos(phase);

    tx_signal   = [up_chirp; ze; tx_fsk];
    rem_samples = mod(length(tx_signal), frame_size);
    if rem_samples > 0
        tx_signal = [tx_signal; zeros(frame_size - rem_samples, 1)];
    end

    fprintf('Đang phát "%s" (%d bits | %d mẫu | %.3f s)...\n', ...
        txt, length(bits), length(tx_signal), length(tx_signal) / fs);

    num_frames = length(tx_signal) / frame_size;
    for k = 1:num_frames
        idx = (k - 1) * frame_size + (1:frame_size);
        deviceWriter(tx_signal(idx));
    end
    for k = 1:4
        deviceWriter(zeros(frame_size, 1));
    end
end