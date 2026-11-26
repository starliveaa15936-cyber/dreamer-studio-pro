# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 片尾收束內建程序化立體聲效合成器（純 NumPy + stdlib wave，零外部檔案依賴）。
音訊時長與畫面特效嚴格 1:1 對齊，結尾使用餘弦包絡歸零（即使不開黑畫面片尾也絕無截斷爆音）：
  - crt_off (0.45s)：CRT 映像管高壓放電嘯叫 + 類比靜電收束 + 消磁低頻 + 斷電「喀」瞬態
  - vortex_collapse (0.60s)：雙耳立體聲旋轉吸捲風噪 + 重力下潛次低音 + 奇點坍縮低頻收束
"""

import os
import wave
import numpy as np


def synthesize_ending_sfx_wav(effect_key: str, output_wav_path: str, sr: int = 44100) -> str:
    """合成高品質立體聲 16-bit WAV 片尾收束音效並寫入 output_wav_path。"""
    rng = np.random.default_rng(42)

    if effect_key == "crt_off":
        # 嚴格對齊 CRT 畫面特效時長 0.45s
        dur = 0.45
        n = int(round(sr * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

        # 1. 高壓馳返線圈高頻墜落（11500Hz -> 120Hz，自然指數衰減）
        f_inst = 11500.0 * np.exp(-t * 14.5) + 120.0
        phase = 2.0 * np.pi * np.cumsum(f_inst) / sr
        chirp = np.sin(phase) * np.exp(-t * 8.2) * 0.36

        # 2. 映像管消磁低頻悶沉餘震（130Hz -> 48Hz）
        f_deg = 82.0 * np.exp(-t * 9.0) + 48.0
        ph_deg = 2.0 * np.pi * np.cumsum(f_deg) / sr
        degauss = np.sin(ph_deg) * np.exp(-((t - 0.09) / 0.085) ** 2) * 0.34

        # 3. 類比電子靜電微噪（立體聲輕微擴展）
        n_l = rng.standard_normal(n).astype(np.float32)
        n_r = rng.standard_normal(n).astype(np.float32)
        env_n = np.exp(-((t - 0.14) / 0.085) ** 2) * 0.18
        static_l = n_l * env_n
        static_r = n_r * env_n

        # 4. 0.35s 處電源繼電器斷開清脆「喀」聲（對齊水平白線縮為中心亮點瞬間）
        click_t = t - 0.35
        click_mask = click_t >= 0.0
        click = np.zeros(n, dtype=np.float32)
        ct = click_t[click_mask]
        click[click_mask] = (
            np.sin(2.0 * np.pi * 210.0 * ct) * np.exp(-ct * 72.0) * 0.52
            + np.sin(2.0 * np.pi * 1850.0 * ct) * np.exp(-ct * 175.0) * 0.28
        )

        left = np.clip(chirp + degauss + static_l + click, -0.95, 0.95)
        right = np.clip(chirp + degauss + static_r + click, -0.95, 0.95)
        tail_ms = 0.035
    else:
        # vortex_collapse: 嚴格對齊漩渦畫面特效時長 0.60s
        dur = 0.60
        n = int(round(sr * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        u = t / dur

        # 1. 雙耳立體聲旋轉吸捲風噪（左右聲道反相多普勒旋轉加速，極具空間吞噬感）
        raw_n = rng.standard_normal(n).astype(np.float32)
        k = np.hanning(23).astype(np.float32)
        k /= k.sum()
        smooth_n = np.convolve(raw_n, k, mode="same")
        rot_phase = 2.0 * np.pi * (3.5 * t + 7.5 * (u ** 3) * dur)
        pan_l = 0.68 + 0.32 * np.sin(rot_phase)
        pan_r = 0.68 - 0.32 * np.sin(rot_phase)
        whoosh_env = np.sin(np.clip(u, 0.0, 1.0) * np.pi) ** 0.78
        whoosh_l = smooth_n * pan_l * whoosh_env * 0.62
        whoosh_r = smooth_n * pan_r * whoosh_env * 0.62

        # 2. 次低音重力螺旋下潛（155Hz -> 34Hz + 微弱五度泛音）
        f_sub = 120.0 * np.exp(-t * 3.4) + 34.0
        ph_sub = 2.0 * np.pi * np.cumsum(f_sub) / sr
        sub_env = np.exp(-((t - 0.29) / 0.20) ** 2)
        sub_drop = (np.sin(ph_sub) * 0.48 + np.sin(ph_sub * 1.5) * 0.14) * sub_env

        # 3. 0.49s 中心奇點坍縮低頻真空吸震「嗡砰」收束點
        imp_t = t - 0.49
        imp_mask = imp_t >= 0.0
        imp = np.zeros(n, dtype=np.float32)
        it = imp_t[imp_mask]
        imp[imp_mask] = (
            np.sin(2.0 * np.pi * 64.0 * it) * np.exp(-it * 34.0) * 0.56
            + np.sin(2.0 * np.pi * 128.0 * it) * np.exp(-it * 55.0) * 0.22
        )

        left = np.clip(whoosh_l + sub_drop + imp, -0.95, 0.95)
        right = np.clip(whoosh_r + sub_drop + imp, -0.95, 0.95)
        tail_ms = 0.045

    # 結尾 raised-cosine 平滑歸零（零截斷爆音）
    tail_n = min(n, max(16, int(round(sr * tail_ms))))
    fade_curve = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, tail_n, dtype=np.float32)))
    left[-tail_n:] *= fade_curve
    right[-tail_n:] *= fade_curve
    left[-1] = 0.0
    right[-1] = 0.0

    stereo = np.stack([left, right], axis=1)
    pcm = (stereo * 32767.0).astype(np.int16)
    os.makedirs(os.path.dirname(os.path.abspath(output_wav_path)), exist_ok=True)
    with wave.open(output_wav_path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return output_wav_path
