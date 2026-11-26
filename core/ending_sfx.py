# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 片尾收束內建程序化音效合成器（純 NumPy + stdlib wave，零外部檔案依賴）。
當使用者未指定外部 SFX 檔案但啟用片尾音效時，自動產生：
  - crt_off：CRT 映像管高壓放電高頻驟降 + 電源斷電清脆「喀」聲（0.52s）
  - vortex_collapse：史詩感低頻吸捲風聲 + 下墜次低音衝擊收尾（0.70s）
"""

import os
import wave
import numpy as np


def synthesize_ending_sfx_wav(effect_key: str, output_wav_path: str, sr: int = 44100) -> str:
    """合成高品質立體聲 16-bit WAV 片尾收束音效並寫入 output_wav_path。"""
    rng = np.random.default_rng(42)

    if effect_key == "crt_off":
        dur = 0.52
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

        # 1. 高壓電子束高頻急速墜落嘯叫（9200Hz -> 140Hz）
        f_inst = 9200.0 * np.exp(-t * 11.5) + 140.0
        phase = 2.0 * np.pi * np.cumsum(f_inst) / sr
        chirp = np.sin(phase) * np.exp(-t * 7.5) * 0.42

        # 2. 電子靜電白噪收束絲聲
        noise = rng.standard_normal(n).astype(np.float32)
        env_n = np.exp(-((t - 0.16) / 0.10) ** 2) * 0.24
        static_hiss = noise * env_n

        # 3. 0.40s 處電源斷開清脆短促「喀」瞬態（高通脈衝 + 180Hz 機殼微震）
        click_t = t - 0.39
        click_mask = click_t >= 0.0
        click = np.zeros(n, dtype=np.float32)
        ct = click_t[click_mask]
        click[click_mask] = (
            np.sin(2.0 * np.pi * 190.0 * ct) * np.exp(-ct * 65.0) * 0.55
            + np.sin(2.0 * np.pi * 1650.0 * ct) * np.exp(-ct * 140.0) * 0.30
        )

        mono = np.clip(chirp + static_hiss + click, -0.95, 0.95)
    else:
        # vortex_collapse: 0.70s 史詩旋渦吸捲風聲 + 低音坍縮收尾
        dur = 0.72
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

        # 1. 旋轉吸捲風噪（簡易移動平均濾波掃頻 + 旋轉調幅）
        raw_n = rng.standard_normal(n).astype(np.float32)
        # 溫和低通平滑避免刺耳
        k = np.hanning(19).astype(np.float32)
        k /= k.sum()
        smooth_n = np.convolve(raw_n, k, mode="same")
        swirl_lfo = 0.65 + 0.35 * np.sin(2.0 * np.pi * (4.0 + 18.0 * (t / dur) ** 2) * t)
        whoosh_env = np.sin(np.clip(t / 0.60, 0.0, 1.0) * np.pi) ** 0.85
        whoosh = smooth_n * swirl_lfo * whoosh_env * 0.65

        # 2. 次低音能量墜落（150Hz -> 36Hz 螺旋下潛）
        f_sub = 150.0 * np.exp(-t * 2.6) + 34.0
        ph_sub = 2.0 * np.pi * np.cumsum(f_sub) / sr
        sub_drop = np.sin(ph_sub) * np.exp(-((t - 0.34) / 0.24) ** 2) * 0.52

        # 3. 0.56s 中心坍縮瞬間低頻「砰」收束點
        imp_t = t - 0.55
        imp_mask = imp_t >= 0.0
        imp = np.zeros(n, dtype=np.float32)
        it = imp_t[imp_mask]
        imp[imp_mask] = np.sin(2.0 * np.pi * 68.0 * it) * np.exp(-it * 24.0) * 0.60

        mono = np.clip(whoosh + sub_drop + imp, -0.95, 0.95)

    # 最後 25ms 強制平滑歸零防爆音
    tail_n = min(n, int(sr * 0.025))
    mono[-tail_n:] *= np.linspace(1.0, 0.0, tail_n, dtype=np.float32)

    stereo = np.stack([mono, mono], axis=1)
    pcm = (stereo * 32767.0).astype(np.int16)
    os.makedirs(os.path.dirname(os.path.abspath(output_wav_path)), exist_ok=True)
    with wave.open(output_wav_path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return output_wav_path
