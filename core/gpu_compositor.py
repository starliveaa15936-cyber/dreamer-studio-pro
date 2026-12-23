# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro v3.1 — ModernGL OpenGL 3.3 全 GPU Shader 渲染引擎。
在單一 GPU Fragment Shader Pass 內原生完成：
  1. 背景運鏡縮放 / 多分鏡卡點轉場（淡入淡出 / 閃白 / 縮放 / 推鏡） / 影片幀直接上載
  2. 背景壓暗 / 四周電影暗角 / 底部護眼暗幕 / 副歌重拍閃光
  3. 4 款節拍反應粒子系統（飄雪 / 熾熱火星 / 櫻花花瓣 / 電影光斑）— 零 CPU 繪圖
  4. 5 款雙色霓虹聲浪（對稱霓虹光柱 / 底部頻譜 / 經典水平 / 環形 CD / 絲綢雙波）— O(1) 每像素 SDF 著色，零 CPU 繪圖
  5. 透明字幕／CD／浮水印覆蓋層 Alpha 合成與整片淡入淡出
若本機無 OpenGL 3.3 或未安裝 moderngl，自動靜默退回 Pillow CPU 管線。
"""

import math
from typing import Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from core.config import (
    normalize_bg_motion_key,
    normalize_color_grade_key,
    normalize_particle_style_key,
    normalize_storyboard_transition_key,
    normalize_wave_style_key,
)
from core.logging_utils import get_logger

logger = get_logger("gpu_compositor")

_TRANS_MODE_MAP = {
    "crossfade": 0,
    "flash_white": 1,
    "zoom_cut": 2,
    "slide_pan": 3,
    "prism_flash": 4,
}

_PARTICLE_MODE_MAP = {
    "none": 0,
    "snow": 1,
    "embers": 2,
    "petals": 3,
    "bokeh": 4,
}

_WAVE_MODE_MAP = {
    "none": 0,
    "symmetric_neon": 1,
    "bottom_spectrum": 2,
    "classic_horizontal": 3,
    "circular_cd": 4,
    "silk_dual": 5,
    "minimal_line": 6,
}

_VERT_SRC = """
#version 330
in vec2 in_pos;
in vec2 in_uv;
out vec2 v_uv;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_uv = in_uv;
}
"""

_FRAG_SRC = """
#version 330
uniform sampler2D u_bg;
uniform sampler2D u_bg_b;
uniform sampler2D u_ov;
uniform vec2 u_res;
uniform float u_time;
uniform float u_beat;
uniform float u_chorus;
uniform vec2 u_uv_scale;
uniform vec2 u_uv_offset;
uniform vec2 u_uv_scale_b;
uniform vec2 u_uv_offset_b;
uniform float u_blend;
uniform int u_trans_mode;
uniform float u_dim_factor;
uniform float u_vignette;
uniform float u_scrim;
uniform vec3 u_flash_rgb;
uniform float u_flash_alpha;
uniform float u_fade_mul;
uniform int u_color_grade;
uniform float u_chroma_ab;

// GPU 粒子與雙色主題
uniform int u_particle_mode;
uniform vec3 u_c1;
uniform vec3 u_c2;
uniform vec3 u_cglow;

// GPU 聲浪（O(1) 每像素 SDF 著色）
uniform int u_wave_mode;
uniform int u_wave_n;
uniform float u_wave_h[96];
uniform float u_wave_p[96];
uniform float u_wave_cy;
uniform float u_wave_width;
uniform float u_wave_bot_y;
uniform vec2 u_cd_center;
uniform float u_cd_rad;

in vec2 v_uv;
out vec4 f_color;

float hash1(float n) {
    return fract(sin(n * 127.1 + 311.7) * 43758.5453123);
}

uniform sampler3D u_look;
uniform sampler3D u_look_b;
uniform vec2 u_look_size;

// 單鏡調色：整組滑桿與 LUT 已預先烘焙成一張 3D 表（core/shot_grade.py），CPU 與 GPU 查同一張表
vec3 apply_look(sampler3D look, float n, vec3 col) {
    if (n < 1.5) return col;
    return texture(look, (clamp(col, 0.0, 1.0) * (n - 1.0) + 0.5) / n).rgb;
}

vec3 sample_a(vec2 uv) {
    vec2 buv = clamp(uv * u_uv_scale + u_uv_offset, vec2(0.001), vec2(0.999));
    return apply_look(u_look, u_look_size.x, texture(u_bg, buv).rgb);
}

vec3 sample_b(vec2 uv) {
    vec2 buv = clamp(uv * u_uv_scale_b + u_uv_offset_b, vec2(0.001), vec2(0.999));
    return apply_look(u_look_b, u_look_size.y, texture(u_bg_b, buv).rgb);
}

vec3 apply_gpu_particles(vec3 col, vec2 px) {
    if (u_particle_mode <= 0) return col;
    float sc = min(u_res.x, u_res.y) / 1080.0;
    float bp = clamp(u_beat, 0.0, 1.0);
    float ch_boost = (u_chorus > 0.5) ? 1.25 : 1.0;
    int cnt = (u_particle_mode == 4) ? 28 : 46;

    for (int i = 0; i < 48; i++) {
        if (i >= cnt) break;
        float fi = float(i);
        float h1 = hash1(fi * 1.13 + 0.7);
        float h2 = hash1(fi * 2.37 + 13.1);
        float h3 = hash1(fi * 3.71 + 29.3);
        float h4 = hash1(fi * 5.19 + 47.9);

        if (u_particle_mode == 1) {
            // snow: 飄雪微光（恆定下落速度避免 u_time*bp 造成粒子瞬移，重拍僅柔和增強光暈）
            float sy = 0.055 + h3 * 0.095;
            float yn = fract(h2 + u_time * sy) * 1.08 - 0.04;
            float xn = fract(h1 + sin(u_time * (0.7 + h4 * 1.1) + fi) * 0.035 + u_time * (0.012 + 0.015 * h4)) * 1.06 - 0.03;
            vec2 c = vec2(xn * u_res.x, yn * u_res.y);
            float rad = max(1.6, (2.2 + h3 * 4.4) * sc * (1.0 + 0.10 * bp));
            float d = length(px - c);
            if (d < rad * 2.6) {
                float a_base = min(0.86, (0.37 + h4 * 0.41) * (0.88 + 0.18 * bp));
                float halo = smoothstep(rad * 2.6, rad * 0.6, d) * a_base * 0.30;
                float core = smoothstep(rad * 1.05, rad * 0.25, d) * a_base;
                col = mix(col, vec3(0.82, 0.92, 1.0), halo);
                col = mix(col, vec3(0.97, 0.99, 1.0), core);
            }
        } else if (u_particle_mode == 2) {
            // embers: 熾熱火星（恆定上升速度避免副歌切換瞬移，重拍僅增強亮度與尺寸）
            float sy = 0.085 + h3 * 0.16;
            float yn = 1.05 - fract(h2 + u_time * sy) * 1.12;
            float sway = sin(u_time * (1.6 + h4 * 2.2) + fi * 1.7) * 0.028;
            float xn = fract(h1 + sway + u_time * (h4 - 0.5) * 0.03) * 1.06 - 0.03;
            vec2 c = vec2(xn * u_res.x, yn * u_res.y);
            float rad = max(1.5, (1.8 + h3 * 3.8) * sc * (1.0 + 0.24 * bp));
            float d = length(px - c);
            if (d < rad * 2.8) {
                float fade_top = clamp(yn * 1.35, 0.0, 1.0);
                float a_base = min(0.95, (0.47 + h4 * 0.45) * fade_top * (0.85 + 0.30 * bp) * (0.95 + 0.15 * (ch_boost - 1.0)));
                vec3 rcol = vec3(1.0, 0.47 + 0.39 * h4, 0.14 + 0.18 * h3);
                float halo = smoothstep(rad * 2.8, rad * 0.4, d) * a_base * 0.36;
                float core = smoothstep(rad * 1.05, rad * 0.2, d) * a_base;
                col += vec3(1.0, 0.43, 0.12) * halo;
                col = mix(col, rcol, core);
            }
        } else if (u_particle_mode == 3) {
            // petals: 櫻花飄瓣（恆定飄落速度避免 u_time*bp 造成瞬移）
            float sy = 0.06 + h3 * 0.09;
            float yn = fract(h2 + u_time * sy) * 1.08 - 0.04;
            float xn = fract(h1 + u_time * (0.035 + 0.025 * h4) + sin(u_time * (1.2 + h3) + fi) * 0.045) * 1.08 - 0.04;
            vec2 c = vec2(xn * u_res.x, yn * u_res.y);
            float rx = max(3.0, (4.2 + h3 * 5.6) * sc);
            float ry = max(2.0, rx * (0.45 + 0.30 * abs(sin(u_time * 2.1 + fi))));
            vec2 rel = (px - c) / vec2(rx, ry);
            float d = length(rel);
            if (d < 1.3) {
                float a = smoothstep(1.25, 0.45, d) * min(0.84, (0.43 + h4 * 0.35) * (0.88 + 0.20 * bp));
                vec3 pcol = vec3(1.0, 0.68 + 0.18 * h4, 0.80 + 0.14 * h3);
                col = mix(col, pcol, a);
            }
        } else if (u_particle_mode == 4) {
            // bokeh: 電影光斑 (節拍呼吸)
            float sx = (h4 - 0.5) * 0.025;
            float sy = -0.015 - h3 * 0.028;
            float xn = fract(h1 + u_time * sx + sin(u_time * 0.45 + fi) * 0.025) * 1.12 - 0.06;
            float yn = fract(h2 + u_time * sy) * 1.12 - 0.06;
            vec2 c = vec2(xn * u_res.x, yn * u_res.y);
            float ps = 1.0 + 0.24 * bp + 0.10 * sin(u_time * 1.4 + fi);
            float rad = max(10.0, (18.0 + h3 * 42.0) * sc * ps);
            float d = length(px - c);
            if (d < rad * 1.25) {
                vec3 bcol = (mod(fi, 2.0) < 0.5) ? u_c1 : u_cglow;
                float a_base = min(0.36, (0.095 + h4 * 0.14) * ch_boost * (0.78 + 0.42 * bp));
                float outer_m = smoothstep(rad * 1.2, rad * 0.45, d) * a_base;
                float inner_m = smoothstep(rad * 0.62, rad * 0.15, d) * a_base * 0.42;
                col += bcol * outer_m + vec3(1.0) * inner_m;
            }
        }
    }
    return clamp(col, 0.0, 1.0);
}

float sample_wave_smooth(float x_norm) {
    float fidx = clamp(x_norm, 0.0, 1.0) * float(max(1, u_wave_n - 1));
    int i0 = int(floor(fidx));
    int i1 = min(u_wave_n - 1, i0 + 1);
    float fr = fract(fidx);
    return mix(u_wave_h[i0], u_wave_h[i1], fr);
}

vec3 apply_gpu_waveform(vec3 col, vec2 px) {
    if (u_wave_mode <= 0 || u_wave_n <= 1) return col;
    float sc = min(u_res.x, u_res.y) / 1080.0;
    float margin_x = u_res.x * ((u_res.y > u_res.x) ? 0.07 : 0.09);
    float span_w = max(1.0, u_res.x - margin_x * 2.0);

    if (u_wave_mode == 1 || u_wave_mode == 2 || u_wave_mode == 3) {
        // 1=symmetric_neon, 2=bottom_spectrum, 3=classic_horizontal
        if (px.x < margin_x - 8.0 || px.x > u_res.x - margin_x + 8.0) return col;
        float rel_x = (px.x - margin_x) / span_w;
        float fidx = rel_x * float(u_wave_n);
        int idx = int(clamp(floor(fidx), 0.0, float(u_wave_n - 1)));
        float cell_u = fract(fidx);
        float bar_half_u = (u_wave_mode == 2) ? 0.34 : 0.30;
        float dx_bar = max(0.0, abs(cell_u - 0.5) - bar_half_u) * (span_w / float(u_wave_n));

        // symmetric_neon 與 CPU 一致：低頻置中向兩側對稱展開並加上邊緣柔化包絡
        int sample_idx = idx;
        float sym_taper = 1.0;
        if (u_wave_mode == 1) {
            float dist_c = abs(rel_x - 0.5) * 2.0;
            sample_idx = int(clamp(floor(dist_c * float(u_wave_n - 1)), 0.0, float(u_wave_n - 1)));
            sym_taper = 0.25 + 0.75 * sin(3.14159265 * clamp(rel_x, 0.0, 1.0));
        }

        float h_val = (clamp(u_wave_h[sample_idx], 0.0, 100.0) / 100.0) * sym_taper;
        float p_val = (clamp(u_wave_p[sample_idx], 0.0, 105.0) / 100.0) * sym_taper;
        vec3 bar_col = mix(u_c1, u_c2, (u_wave_mode == 1) ? abs(rel_x - 0.5) * 2.0 : float(idx) / float(max(1, u_wave_n - 1)));

        float min_dim = min(u_res.x, u_res.y);

        if (u_wave_mode == 2) {
            // bottom_spectrum（以 min(W, H) 縮放，避免 9:16 直式聲浪過高撞到字幕）
            float max_h = min_dim * ((u_res.y > u_res.x) ? 0.155 : 0.19);
            float bh = max(4.0 * sc, h_val * max_h);
            float top_y = u_wave_bot_y - bh;
            float dy_bar = max(0.0, max(top_y - px.y, px.y - u_wave_bot_y));
            float dist = length(vec2(dx_bar, dy_bar));
            float body = smoothstep(2.0 * sc, 0.2 * sc, dist);
            float glow = exp(-dist / (9.0 * sc)) * 0.42;
            col += u_cglow * glow;
            col = mix(col, mix(bar_col, vec3(1.0), 0.18), body * 0.92);
            // 峰值頂帽
            float py_cap = u_wave_bot_y - max(bh + 3.0 * sc, p_val * max_h);
            float d_cap = length(vec2(dx_bar, abs(px.y - py_cap)));
            float cap_m = smoothstep(2.4 * sc, 0.5 * sc, d_cap);
            col = mix(col, vec3(1.0), cap_m * 0.85);
        } else {
            // symmetric_neon (1) or classic_horizontal (3)
            float max_hh = min_dim * ((u_wave_mode == 1) ? 0.125 : 0.095);
            float hh = max(3.0 * sc, h_val * max_hh);
            float dy_bar = max(0.0, abs(px.y - u_wave_cy) - hh);
            float dist = length(vec2(dx_bar, dy_bar));
            float body = smoothstep(2.0 * sc, 0.2 * sc, dist);
            float glow = exp(-dist / (10.0 * sc)) * ((u_wave_mode == 1) ? 0.48 : 0.34);
            col += u_cglow * glow;
            col = mix(col, mix(bar_col, vec3(1.0), 0.22), body * 0.94);
            if (u_wave_mode == 1) {
                float p_hh = max(hh + 3.0 * sc, p_val * max_hh);
                float d_cap = length(vec2(dx_bar, abs(abs(px.y - u_wave_cy) - p_hh)));
                float cap_m = smoothstep(2.2 * sc, 0.4 * sc, d_cap);
                col = mix(col, vec3(1.0), cap_m * 0.82);
            }
        }
    } else if (u_wave_mode == 4) {
        // circular_cd: 圍繞 CD 環形聲浪
        vec2 dp = px - u_cd_center;
        float r_px = length(dp);
        float max_ext = max(36.0 * sc, u_cd_rad * 0.68);
        if (r_px < u_cd_rad - 6.0 * sc || r_px > u_cd_rad + max_ext + 18.0 * sc) return col;
        float ang = atan(dp.y, dp.x); // -pi..pi
        // 與 CPU 一致：從 12 點鐘方向 (-pi/2) 起算並左右鏡像對稱低頻
        float norm_a = fract((ang + 1.57079633) / 6.28318530);
        float mir_a = 1.0 - abs(norm_a * 2.0 - 1.0);
        float fidx = norm_a * float(u_wave_n);
        int idx = int(clamp(floor(mir_a * float(u_wave_n - 1)), 0.0, float(u_wave_n - 1)));
        float cell_u = fract(fidx);
        float arc_step = (6.28318530 * max(u_cd_rad, 20.0)) / float(u_wave_n);
        float dx_arc = max(0.0, abs(cell_u - 0.5) - 0.28) * arc_step;
        float h_val = clamp(u_wave_h[idx], 0.0, 100.0) / 100.0;
        float bar_len = max(4.0 * sc, h_val * max_ext);
        float r0 = u_cd_rad + 4.0 * sc;
        float r1 = r0 + bar_len;
        float dr = max(0.0, max(r0 - r_px, r_px - r1));
        float dist = length(vec2(dx_arc, dr));
        vec3 bar_col = mix(u_c1, u_c2, mir_a);
        float body = smoothstep(2.0 * sc, 0.2 * sc, dist);
        float glow = exp(-dist / (9.0 * sc)) * 0.45;
        col += u_cglow * glow;
        col = mix(col, mix(bar_col, vec3(1.0), 0.20), body * 0.92);
    } else if (u_wave_mode == 5) {
        // silk_dual: 絲綢霓虹雙波（左右對稱能量＋柔和緞帶填色，對齊 CPU 觀感）
        if (px.x < margin_x || px.x > u_res.x - margin_x) return col;
        float rel_x = (px.x - margin_x) / span_w;
        float mir_x = abs(rel_x - 0.5) * 2.0;
        float env = sin(3.14159265 * rel_x);
        float amp = (sample_wave_smooth(mir_x) / 100.0) * (min(u_res.x, u_res.y) * 0.115) * env;
        float y1 = u_wave_cy - amp * (0.62 + 0.38 * sin(rel_x * 12.0 + u_time * 3.2));
        float y2 = u_wave_cy + amp * (0.58 + 0.32 * cos(rel_x * 10.0 - u_time * 2.7));
        float d1 = abs(px.y - y1);
        float d2 = abs(px.y - y2);
        // 緞帶半透明內部填色
        float in_band = smoothstep(2.0 * sc, -2.0 * sc, max(y1 - px.y, px.y - y2));
        col = mix(col, mix(u_c1, u_c2, mir_x), in_band * 0.24);
        float line1 = smoothstep(3.2 * sc, 0.6 * sc, d1);
        float line2 = smoothstep(2.8 * sc, 0.5 * sc, d2);
        float g1 = exp(-d1 / (12.0 * sc)) * 0.46;
        float g2 = exp(-d2 / (11.0 * sc)) * 0.40;
        col += u_c1 * g1 + u_c2 * g2;
        col = mix(col, mix(u_c1, vec3(1.0), 0.45), line1 * 0.95);
        col = mix(col, mix(u_c2, vec3(1.0), 0.40), line2 * 0.90);
    } else if (u_wave_mode == 6) {
        // minimal_line: 日系極細紡錘白絲線（支援 40%~100% 自訂寬度 u_wave_width）
        float w_frac = clamp(u_wave_width, 0.35, 1.0);
        float min_margin = u_res.x * (1.0 - w_frac) * 0.5;
        float min_span = max(1.0, u_res.x - min_margin * 2.0);
        if (px.x < min_margin - 4.0 * sc || px.x > u_res.x - min_margin + 4.0 * sc) return col;
        float rel_x = clamp((px.x - min_margin) / min_span, 0.0, 1.0);
        float dist_c = abs(rel_x - 0.5) * 2.0;
        float taper_spread = clamp(0.38 + (w_frac - 0.40) * 0.72, 0.38, 0.84);
        float taper = exp(-pow(dist_c / taper_spread, 2.8));
        float dy = abs(px.y - u_wave_cy);

        // 1.5px 橫向發光基準細絲線
        float base_line = smoothstep(1.6 * sc, 0.25 * sc, dy) * (0.35 + 0.55 * (1.0 - pow(dist_c, 4.0)));
        float base_glow = exp(-dy / max(1.2, 3.2 * sc)) * 0.22;
        vec3 line_tint = mix(vec3(1.0), u_c1, 0.18);
        col += line_tint * base_glow;
        col = mix(col, vec3(1.0), base_line * 0.88);

        // 對稱極細針絲（隨寬度動態加密）
        if (taper > 0.015) {
            float n_fil = max(60.0, floor(78.0 * w_frac + 0.5));
            float f_pos = rel_x * n_fil;
            float nearest_i = clamp(floor(f_pos + 0.5), 0.0, n_fil);
            float dx_fil = abs(f_pos - nearest_i) * (min_span / n_fil);
            float fil_dist_c = abs(nearest_i / n_fil - 0.5) * 2.0;
            float fil_taper = exp(-pow(fil_dist_c / taper_spread, 2.8));
            float h_norm = clamp(sample_wave_smooth(min(1.0, fil_dist_c * 1.35)) / 100.0, 0.0, 1.0);
            float max_hh = min(u_res.x, u_res.y) * 0.052;
            float hh = h_norm * max_hh * fil_taper;
            if (hh > 0.8 * sc) {
                float dy_fil = max(0.0, dy - hh);
                float d_fil = length(vec2(dx_fil, dy_fil));
                float fil_core = smoothstep(1.45 * sc, 0.2 * sc, d_fil);
                float fil_glow = exp(-d_fil / max(1.4, 4.2 * sc)) * 0.26 * fil_taper;
                col += mix(u_cglow, vec3(1.0), 0.65) * fil_glow;
                col = mix(col, vec3(1.0), fil_core * 0.86);
            }
        }
    }
    return clamp(col, 0.0, 1.0);
}

void main() {
    vec3 col;
    float r = clamp(u_blend, 0.0, 1.0);
    if (r <= 0.002) {
        if (u_chroma_ab > 0.0005) {
            vec2 ab = vec2(u_chroma_ab, 0.0);
            col = vec3(sample_a(v_uv + ab).r, sample_a(v_uv).g, sample_a(v_uv - ab).b);
        } else {
            col = sample_a(v_uv);
        }
    } else if (r >= 0.998) {
        col = sample_b(v_uv);
    } else if (u_trans_mode == 1) {
        vec3 base_c = mix(sample_a(v_uv), sample_b(v_uv), r);
        float fl = pow(sin(3.14159265 * r), 1.5) * 0.82;
        col = mix(base_c, vec3(1.0), min(0.88, fl));
    } else if (u_trans_mode == 2) {
        float za = 1.0 + 0.16 * r;
        float zb = 1.0 + 0.16 * (1.0 - r);
        vec2 uva = (v_uv - vec2(0.5)) / za + vec2(0.5);
        vec2 uvb = (v_uv - vec2(0.5)) / zb + vec2(0.5);
        col = mix(sample_a(uva), sample_b(uvb), r);
    } else if (u_trans_mode == 3) {
        float ease = r * r * (3.0 - 2.0 * r);
        float sx = v_uv.x + ease;
        if (sx < 1.0) {
            col = sample_a(vec2(sx, v_uv.y));
        } else {
            col = sample_b(vec2(sx - 1.0, v_uv.y));
        }
    } else if (u_trans_mode == 4) {
        // prism_flash: 日系稜鏡色差閃白切鏡
        float fl = pow(sin(3.14159265 * r), 1.45);
        vec2 ab = vec2(0.024 * fl, 0.005 * fl);
        vec3 ca = vec3(sample_a(v_uv + ab).r, sample_a(v_uv).g, sample_a(v_uv - ab).b);
        vec3 cb = vec3(sample_b(v_uv + ab).r, sample_b(v_uv).g, sample_b(v_uv - ab).b);
        vec3 base_c = mix(ca, cb, r);
        vec3 prism_tint = vec3(1.0, 0.95 + 0.05 * sin(v_uv.x * 6.28318), 0.97 + 0.03 * cos(v_uv.y * 6.28318));
        col = mix(base_c, prism_tint, min(0.90, fl * 0.88));
    } else {
        col = mix(sample_a(v_uv), sample_b(v_uv), r);
    }

    col *= u_dim_factor;

    // 零耗時單 Pass 電影調色濾鏡 (1=cyber_cool, 2=warm_film, 3=jp_clean, 4=dark_cinema, 5=airy_bloom)
    if (u_color_grade == 1) {
        col = clamp((col - 0.5) * 1.12 + 0.5, 0.0, 1.0);
        col *= vec3(0.88, 1.02, 1.14);
    } else if (u_color_grade == 2) {
        col = mix(vec3(0.06, 0.04, 0.02), col, 0.94);
        col *= vec3(1.10, 1.02, 0.88);
    } else if (u_color_grade == 3) {
        col = clamp(col * 1.08 + vec3(0.03, 0.04, 0.05), 0.0, 1.0);
        col = mix(vec3(dot(col, vec3(0.299, 0.587, 0.114))), col, 0.88);
    } else if (u_color_grade == 4) {
        col = clamp((col - 0.48) * 1.24 + 0.44, 0.0, 1.0);
        col *= vec3(0.95, 0.98, 1.04);
    } else if (u_color_grade == 5) {
        // airy_bloom: 日系空氣柔焦溢光（暗部柔和粉調提亮＋高光柔霧溢光）
        float luma = dot(col, vec3(0.299, 0.587, 0.114));
        col = clamp(col * 0.96 + vec3(0.032, 0.030, 0.036), 0.0, 1.0);
        float hi = smoothstep(0.56, 0.96, luma);
        col = clamp(col + vec3(1.0, 0.96, 0.97) * (hi * 0.12), 0.0, 1.0);
    }

    if (u_vignette > 0.5) {
        vec2 d = (v_uv - vec2(0.5)) * 2.0;
        float dist = length(d);
        float vig = smoothstep(0.65, 1.48, dist);
        col *= (1.0 - vig * 0.42);
    }

    if (u_scrim > 0.5) {
        float sc = smoothstep(0.52, 0.98, v_uv.y);
        col *= (1.0 - sc * 0.52);
    }

    if (u_flash_alpha > 0.001) {
        col = mix(col, u_flash_rgb, u_flash_alpha);
    }

    vec2 px = v_uv * u_res;
    col = apply_gpu_particles(col, px);
    col = apply_gpu_waveform(col, px);

    vec4 ov = texture(u_ov, v_uv);
    vec3 out_rgb = mix(col, ov.rgb, ov.a) * u_fade_mul;
    f_color = vec4(clamp(out_rgb, 0.0, 1.0), 1.0);
}
"""


_COLOR_GRADE_MAP = {
    "none": 0,
    "cyber_cool": 1,
    "warm_film": 2,
    "jp_clean": 3,
    "dark_cinema": 4,
    "airy_bloom": 5,
}


def is_gpu_shader_available() -> bool:
    try:
        import moderngl  # noqa: F401
        return True
    except Exception:
        return False


class GpuFrameCompositor:
    """基於 ModernGL 的單次 Pass 全 GPU 渲染引擎（背景運鏡／轉場＋粒子＋聲浪＋覆蓋層）。"""

    def __init__(self, width: int, height: int):
        import moderngl

        self.W = int(width)
        self.H = int(height)
        self.ctx = None
        self.prog = None
        self.vbo = None
        self.vao = None
        self.fbo_tex = None
        self.fbo = None
        self._bg_tex = None
        self._bg_key = None
        self._bg_b_tex = None
        self._bg_b_key = None
        self._ov_tex = None
        self._looks = {}
        self._released = False

        try:
            self.ctx = moderngl.create_standalone_context()
            self.renderer_name = str(self.ctx.info.get("GL_RENDERER") or "OpenGL GPU")
            self.prog = self.ctx.program(vertex_shader=_VERT_SRC, fragment_shader=_FRAG_SRC)

            # 直接在 NDC Y 軸輸出 Top-Down 座標，讓 fbo.read_into() 讀回即為正向 RGB，免除每幀 CPU 垂直翻轉拷貝
            quad = np.array([
                -1.0, -1.0, 0.0, 0.0,
                 1.0, -1.0, 1.0, 0.0,
                -1.0,  1.0, 0.0, 1.0,
                 1.0,  1.0, 1.0, 1.0,
            ], dtype="f4")
            self.vbo = self.ctx.buffer(quad.tobytes())
            self.vao = self.ctx.simple_vertex_array(self.prog, self.vbo, "in_pos", "in_uv")

            self.fbo_tex = self.ctx.texture((self.W, self.H), 3)
            self.fbo = self.ctx.framebuffer(color_attachments=[self.fbo_tex])
            self._readback_buf = np.empty((self.H, self.W, 3), dtype=np.uint8)

            self._ov_tex = self.ctx.texture((self.W, self.H), 4)
            self._ov_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self._zeros96 = [0.0] * 96
        except Exception:
            self.release()
            raise

    def _upload_rgb_bytes(self, slot: str, bw: int, bh: int, raw: bytes, key: object = None) -> None:
        import moderngl
        if slot == "b":
            if key is not None and self._bg_b_key == key and self._bg_b_tex is not None:
                return
            if self._bg_b_tex is None or self._bg_b_tex.size != (bw, bh):
                if self._bg_b_tex is not None:
                    self._bg_b_tex.release()
                self._bg_b_tex = self.ctx.texture((bw, bh), 3, raw)
                self._bg_b_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            else:
                self._bg_b_tex.write(raw)
            self._bg_b_key = key
        else:
            if key is not None and self._bg_key == key and self._bg_tex is not None:
                return
            if self._bg_tex is None or self._bg_tex.size != (bw, bh):
                if self._bg_tex is not None:
                    self._bg_tex.release()
                self._bg_tex = self.ctx.texture((bw, bh), 3, raw)
                self._bg_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            else:
                self._bg_tex.write(raw)
            self._bg_key = key

    def _try_swap_cached_slot(self, slot: str, key: object) -> bool:
        """若目標 key 已存在於另一個紋理槽（例如分鏡轉場結束時 slot B 變成新的 slot A），直接 O(1) 交換指標免重複上傳。

        每幀先載入 A 再載入 B，因此 B 不得取走 A：前後兩鏡使用同一張圖時，兩槽各需一份。
        """
        if key is None:
            return False
        if slot == "b":
            if self._bg_b_key == key and self._bg_b_tex is not None:
                return True
        else:
            if self._bg_key == key and self._bg_tex is not None:
                return True
            if self._bg_b_key == key and self._bg_b_tex is not None:
                self._bg_tex, self._bg_b_tex = self._bg_b_tex, self._bg_tex
                self._bg_key, self._bg_b_key = self._bg_b_key, self._bg_key
                return True
        return False

    def set_background_image(self, bg_rgb: Image.Image, key: object = None, slot: str = "a") -> None:
        if self._try_swap_cached_slot(slot, key):
            return
        if bg_rgb.mode != "RGB":
            bg_rgb = bg_rgb.convert("RGB")
        bw, bh = bg_rgb.size
        self._upload_rgb_bytes(slot, bw, bh, bg_rgb.tobytes(), key=key)

    def set_background_array(self, arr_rgb: np.ndarray, key: object = None, slot: str = "a") -> None:
        if self._try_swap_cached_slot(slot, key):
            return
        if arr_rgb.ndim != 3 or arr_rgb.shape[2] < 3:
            raise ValueError("Expected RGB numpy array (H, W, 3)")
        if arr_rgb.shape[2] > 3:
            arr_rgb = arr_rgb[:, :, :3]
        if arr_rgb.dtype != np.uint8:
            arr_rgb = arr_rgb.astype(np.uint8)
        arr_c = np.ascontiguousarray(arr_rgb)
        bh, bw = arr_c.shape[:2]
        self._upload_rgb_bytes(slot, bw, bh, arr_c.tobytes(), key=key)

    @staticmethod
    def _compute_uv_rect(zoom: float, pan_x_norm: float, pan_y_norm: float, tex_size: Tuple[int, int], out_w: int, out_h: int) -> Tuple[Tuple[float, float], Tuple[float, float]]:
        tw, th = max(1, tex_size[0]), max(1, tex_size[1])
        tex_ar = tw / float(th)
        out_ar = out_w / float(max(1, out_h))
        if tex_ar > out_ar:
            sx_base = out_ar / tex_ar
            sy_base = 1.0
        else:
            sx_base = 1.0
            sy_base = tex_ar / out_ar
        z = max(1.0, float(zoom))
        sx = sx_base / z
        sy = sy_base / z
        mx = (1.0 - sx) * 0.5
        my = (1.0 - sy) * 0.5
        ox = mx + max(-mx, min(mx, float(pan_x_norm) * mx))
        oy = my + max(-my, min(my, float(pan_y_norm) * my))
        return (sx, sy), (ox, oy)

    def _use_look(self, shot, unit: int) -> float:
        """Bind one shot's colour table. Returns its size, or 0 for an unchanged shot."""
        from core.shot_grade import grade_key, table

        key = grade_key(shot) if shot else None
        if key is None:
            return 0.0
        texture = self._looks.pop(key, None)
        if texture is None:
            while len(self._looks) >= 12:
                self._looks.pop(next(iter(self._looks))).release()
            data = table(key)
            texture = self.ctx.texture3d((data.shape[0],) * 3, 3, data.astype("f2").tobytes(), alignment=1, dtype="f2")
            texture.repeat_x = texture.repeat_y = texture.repeat_z = False
        self._looks[key] = texture  # Most recently used last.
        texture.use(location=unit)
        return float(texture.size[0])

    @staticmethod
    def _apply_view(uv, view):
        """Limit a slot to one shot's camera view: (left, top, size, mirror_x, mirror_y) on the canvas."""
        if view is None:
            return uv
        left, top, size, *mirrored = view
        scale, offset = [], []
        for s, o, start, mirror in zip(*uv, (left, top), mirrored):
            scale.append(-s * size if mirror else s * size)
            offset.append(o + s * (1 - start if mirror else start))
        return tuple(scale), tuple(offset)

    def compose_frame(
        self,
        overlay_rgba: Image.Image,
        *,
        t: float = 0.0,
        beat_pulse: float = 0.0,
        is_chorus: bool = False,
        zoom: float = 1.0,
        pan_x_norm: float = 0.0,
        pan_y_norm: float = 0.0,
        zoom_b: Optional[float] = None,
        pan_x_b: Optional[float] = None,
        pan_y_b: Optional[float] = None,
        blend_ratio: float = 0.0,
        transition: str = "crossfade",
        bg_dim_pct: int = 0,
        enable_vignette: bool = False,
        enable_scrim: bool = False,
        flash_rgb: Tuple[int, int, int] = (255, 255, 255),
        flash_alpha: float = 0.0,
        fade_mul: float = 1.0,
        particle_style: str = "none",
        wave_style: str = "none",
        wave_heights: Optional[Sequence[float]] = None,
        wave_peaks: Optional[Sequence[float]] = None,
        wave_cy: float = 0.0,
        wave_bot_y: float = 0.0,
        wave_width_pct: float = 86.0,
        cd_center: Tuple[float, float] = (0.0, 0.0),
        cd_rad: float = 100.0,
        color_primary: Tuple[int, int, int] = (56, 189, 248),
        color_secondary: Tuple[int, int, int] = (244, 114, 182),
        color_glow: Tuple[int, int, int] = (56, 189, 248),
        color_grade: str = "none",
        chroma_ab: float = 0.0,
        view=None,
        view_b=None,
        look=None,
        look_b=None,
    ) -> np.ndarray:
        if self._bg_tex is None:
            raise RuntimeError("GPU compositor background texture not initialized.")
        if overlay_rgba.mode != "RGBA":
            overlay_rgba = overlay_rgba.convert("RGBA")
        if overlay_rgba.size != (self.W, self.H):
            overlay_rgba = overlay_rgba.resize((self.W, self.H), Image.BILINEAR)

        self._ov_tex.write(overlay_rgba.tobytes())

        uv_s, uv_o = self._apply_view(
            self._compute_uv_rect(zoom, pan_x_norm, pan_y_norm, self._bg_tex.size, self.W, self.H), view)
        tex_b = self._bg_b_tex if (self._bg_b_tex is not None and blend_ratio > 0.002) else self._bg_tex
        zb = zoom if zoom_b is None else zoom_b
        pxb = pan_x_norm if pan_x_b is None else pan_x_b
        pyb = pan_y_norm if pan_y_b is None else pan_y_b
        uv_sb, uv_ob = self._apply_view(self._compute_uv_rect(zb, pxb, pyb, tex_b.size, self.W, self.H), view_b)

        self.fbo.use()
        self.ctx.viewport = (0, 0, self.W, self.H)
        self._bg_tex.use(location=0)
        tex_b.use(location=1)
        self._ov_tex.use(location=2)

        self.prog["u_bg"].value = 0
        self.prog["u_bg_b"].value = 1
        self.prog["u_ov"].value = 2
        self.prog["u_look"].value = 3
        self.prog["u_look_b"].value = 4
        self.prog["u_look_size"].value = (self._use_look(look, 3), self._use_look(look_b, 4))
        self.prog["u_res"].value = (float(self.W), float(self.H))
        self.prog["u_time"].value = float(t)
        self.prog["u_beat"].value = float(beat_pulse)
        self.prog["u_chorus"].value = 1.0 if is_chorus else 0.0
        self.prog["u_uv_scale"].value = uv_s
        self.prog["u_uv_offset"].value = uv_o
        self.prog["u_uv_scale_b"].value = uv_sb
        self.prog["u_uv_offset_b"].value = uv_ob
        self.prog["u_blend"].value = max(0.0, min(1.0, float(blend_ratio))) if (self._bg_b_tex is not None) else 0.0
        self.prog["u_trans_mode"].value = _TRANS_MODE_MAP.get(
            normalize_storyboard_transition_key(transition or "crossfade"), 0
        )
        self.prog["u_dim_factor"].value = max(0.15, 1.0 - max(0, min(80, int(bg_dim_pct))) / 100.0)
        self.prog["u_vignette"].value = 1.0 if enable_vignette else 0.0
        self.prog["u_scrim"].value = 1.0 if enable_scrim else 0.0
        self.prog["u_flash_rgb"].value = (flash_rgb[0] / 255.0, flash_rgb[1] / 255.0, flash_rgb[2] / 255.0)
        self.prog["u_flash_alpha"].value = max(0.0, min(0.85, float(flash_alpha)))
        self.prog["u_fade_mul"].value = max(0.0, min(1.0, float(fade_mul)))
        self.prog["u_color_grade"].value = _COLOR_GRADE_MAP.get(normalize_color_grade_key(color_grade or "none"), 0)
        self.prog["u_chroma_ab"].value = max(0.0, min(0.012, float(chroma_ab)))

        self.prog["u_particle_mode"].value = _PARTICLE_MODE_MAP.get(
            normalize_particle_style_key(particle_style or "none"), 0
        )
        self.prog["u_c1"].value = (color_primary[0] / 255.0, color_primary[1] / 255.0, color_primary[2] / 255.0)
        self.prog["u_c2"].value = (color_secondary[0] / 255.0, color_secondary[1] / 255.0, color_secondary[2] / 255.0)
        self.prog["u_cglow"].value = (color_glow[0] / 255.0, color_glow[1] / 255.0, color_glow[2] / 255.0)

        w_key = "none" if not wave_style or str(wave_style).strip().lower() == "none" else normalize_wave_style_key(wave_style)
        w_mode = _WAVE_MODE_MAP.get(w_key, 0)
        if w_mode > 0 and wave_heights is not None and len(wave_heights) > 1:
            n_w = min(96, len(wave_heights))
            h_pad = [float(wave_heights[i]) for i in range(n_w)] + [0.0] * (96 - n_w)
            if wave_peaks is not None and len(wave_peaks) >= n_w:
                p_pad = [float(wave_peaks[i]) for i in range(n_w)] + [0.0] * (96 - n_w)
            else:
                p_pad = h_pad
            self.prog["u_wave_mode"].value = w_mode
            self.prog["u_wave_n"].value = n_w
            self.prog["u_wave_h"].value = h_pad
            self.prog["u_wave_p"].value = p_pad
            self.prog["u_wave_cy"].value = float(wave_cy)
            if "u_wave_width" in self.prog:
                self.prog["u_wave_width"].value = max(0.35, min(1.0, float(wave_width_pct) / 100.0))
            self.prog["u_wave_bot_y"].value = float(wave_bot_y)
            self.prog["u_cd_center"].value = (float(cd_center[0]), float(cd_center[1]))
            self.prog["u_cd_rad"].value = float(max(20.0, cd_rad))
        else:
            self.prog["u_wave_mode"].value = 0
            self.prog["u_wave_n"].value = 0

        import moderngl
        self.vao.render(moderngl.TRIANGLE_STRIP)
        self.fbo.read_into(self._readback_buf, components=3, alignment=1)
        return self._readback_buf

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        for obj in (*self._looks.values(), self._bg_tex, self._bg_b_tex, self._ov_tex, self.fbo, self.fbo_tex, self.vao, self.vbo, self.prog, self.ctx):
            if obj is not None:
                try:
                    obj.release()
                except Exception:
                    pass


def create_gpu_compositor(width: int, height: int) -> Optional[GpuFrameCompositor]:
    """嘗試建立 GPU 合成器；若環境不支援 OpenGL 3.3 或未裝 moderngl 則回傳 None。"""
    if not is_gpu_shader_available():
        return None
    try:
        comp = GpuFrameCompositor(width, height)
        logger.info("已啟用全 GPU Shader 合成加速（背景＋轉場＋粒子＋聲浪）：%s (%dx%d)", comp.renderer_name, width, height)
        return comp
    except Exception:
        logger.warning("GPU Shader 合成器初始化失敗，自動退回 Pillow CPU 合成", exc_info=True)
        return None


def compute_motion_uv_params(
    t: float,
    motion_style: str,
    bass_energy: float = 0.0,
    beat_pulse: float = 0.0,
    is_chorus: bool = False,
) -> Tuple[float, float, float]:
    """計算靜態背景在 GPU Shader 中的 (zoom, pan_x_norm, pan_y_norm) 參數。"""
    motion_key = normalize_bg_motion_key(motion_style)
    if motion_key == "static":
        return 1.0, 0.0, 0.0
    if motion_key == "beat_pulse":
        bp = max(0.0, min(1.0, float(beat_pulse)))
        be = max(0.0, min(1.0, float(bass_energy)))
        z = 1.04 + 0.045 * bp + 0.015 * be + (0.02 if is_chorus else 0.0)
        px = math.sin(t * 0.55) * 0.35
        py = math.cos(t * 0.43) * 0.35
        return z, px, py
    if motion_key == "cinema_pan":
        z = 1.08 + 0.018 * math.sin(t * 0.30)
        px = math.sin(t * 0.26) * 0.65
        py = math.cos(t * 0.20) * 0.30
        return z, px, py
    # 呼吸微縮放 / 呼吸＋微光點：純粹平順緩慢呼吸，嚴禁疊加重拍跳動造成畫面晃動
    z = 1.032 + 0.024 * math.sin(t * 0.42)
    px = math.sin(t * 0.22) * 0.14
    py = math.cos(t * 0.18) * 0.12
    return z, px, py
